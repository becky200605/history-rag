"""将 Nexent 北向对话流转换为工作区事件。"""

import logging
import os
import re
from collections.abc import AsyncIterator
from hashlib import sha256
from hmac import compare_digest, digest
from json import JSONDecodeError, dumps, loads
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from anyio import CancelScope
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StringConstraints

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/internal/nexent", include_in_schema=False)

Mode = Literal["evidence", "comparison", "research"]
SKILLS = {
    "evidence": "history-evidence-qa（循证问答）",
    "comparison": "history-fiscal-comparison（财政比较）",
    "research": "history-thematic-research（专题研究）",
}
TOOL_LABELS = {
    "search_history_evidence": "检索史料",
    "calculate_fiscal_comparison": "比较财政数据",
    "verify_fiscal_table": "核验表格",
    "get_history_asset": "读取资产和表格",
    "search_history_graph": "查询图谱证据",
}
SESSION_PATTERN = re.compile(r"([1-9][0-9]{0,18})\.([a-f0-9]{64})")


class HistoryChatRequest(BaseModel):
    user_id: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)]
    mode: Mode
    session: Annotated[str, StringConstraints(max_length=84)] | None = None


def _make_session(secret: str, user_id: str, agent_name: str, conversation_id: int) -> str:
    payload = dumps(["history-rag", user_id, agent_name, conversation_id], separators=(",", ":"))
    signature = digest(sha256(secret.encode()).digest(), payload.encode(), "sha256").hex()
    return f"{conversation_id}.{signature}"


def _read_session(value: str, secret: str, user_id: str, agent_name: str) -> int:
    match = SESSION_PATTERN.fullmatch(value)
    if match:
        conversation_id = int(match[1])
        if compare_digest(value, _make_session(secret, user_id, agent_name, conversation_id)):
            return conversation_id
    raise HTTPException(400, "会话无效，请新建会话。")


def _event(kind: str, **data: object) -> str:
    return f"data: {dumps({'type': kind, **data}, ensure_ascii=False)}\n\n"


async def _read_events(lines: AsyncIterator[str]) -> AsyncIterator[dict]:
    data: list[str] = []
    async for line in lines:
        if line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
        elif not line and data:
            try:
                payload = loads("\n".join(data))
            except JSONDecodeError:
                logger.debug("跳过无法解析的 Nexent 流式事件")
            else:
                if isinstance(payload, dict):
                    yield payload
            data.clear()


def _source_rows(content: object) -> list[dict]:
    if isinstance(content, str):
        try:
            content = loads(content)
        except JSONDecodeError:
            return []
    sources = []
    for item in content if isinstance(content, list) else []:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        sign = item.get("tool_sign")
        index = item.get("cite_index")
        if not isinstance(url, str) or not isinstance(sign, str) or not re.fullmatch("[a-z]", sign) or type(index) is not int or index < 0:
            continue
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username is not None or re.search(r"[\s<>]", url):
            continue
        title = item.get("title")
        sources.append({"id": f"{sign}{index}", "url": url, "title": title[:200] if isinstance(title, str) and title.strip() else parsed.hostname})
    return sources


async def _website_stream(response: httpx.Response, data: HistoryChatRequest, secret: str, agent_name: str, conversation_id: int | None) -> AsyncIterator[str]:
    answer_received = False
    complete = False
    try:
        if conversation_id is not None:
            yield _event("session", session=_make_session(secret, data.user_id, agent_name, conversation_id))
        async for payload in _read_events(response.aiter_lines()):
            kind = payload.get("type")
            content = payload.get("content")
            if kind == "conversation_created" and conversation_id is None and isinstance(content, dict):
                new_id = content.get("conversation_id")
                if type(new_id) is int and new_id > 0:
                    conversation_id = new_id
                    yield _event("session", session=_make_session(secret, data.user_id, agent_name, conversation_id))
            elif kind == "final_answer" and isinstance(content, str) and not payload.get("depth") and not payload.get("parent_invocation_id"):
                phase = payload.get("answer_phase")
                if content:
                    answer_received = True
                if phase in {"complete", None}:
                    complete = True
                yield _event("answer", text=content, append=phase == "delta")
            elif kind == "model_attempt_control" and payload.get("phase") == "rollback" and not payload.get("depth"):
                answer_received = False
                complete = False
                yield _event("answer", text="", append=False, reset=True)
            elif kind == "search_content":
                if citations := _source_rows(content):
                    yield _event("references", citations=citations)
            elif kind == "tool":
                tool_name = payload.get("tool_name") or (content.get("name") if isinstance(content, dict) else content)
                if isinstance(tool_name, str):
                    label = next((label for name, label in TOOL_LABELS.items() if tool_name.endswith(name)), "正在调用工具")
                    yield _event("tool", label=label)
            elif kind == "error":
                yield _event("error", message="Nexent 本轮运行失败，请重试。")
                return
        if not (answer_received and complete):
            yield _event("error", message="Nexent 未返回完整回答，请重试。")
        else:
            yield _event("done")
    except httpx.HTTPError as exc:
        logger.warning("Nexent 流式连接异常，类型=%s", type(exc).__name__)
        yield _event("error", message="回复连接中断，请重试。")
    finally:
        with CancelScope(shield=True):
            await response.aclose()


@router.post("/chat")
async def chat(
    data: HistoryChatRequest,
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
):
    secret = os.getenv("HISTORY_NEXENT_PROXY_TOKEN", "").strip()
    if not secret or not compare_digest((authorization or "").encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401, "研究入口服务鉴权失败。")

    address = os.getenv("HISTORY_NEXENT_BASE_URL", "").strip().rstrip("/")
    api_key = os.getenv("HISTORY_NEXENT_API_KEY", "").strip()
    agent_name = os.getenv("HISTORY_NEXENT_AGENT_NAME", "").strip()
    if not (address and api_key and agent_name):
        raise HTTPException(503, "财政史研究入口尚未配置。")

    conversation_id = _read_session(data.session, secret, data.user_id, agent_name) if data.session else None
    body = {
        "agent_name": agent_name,
        "query": f"当前任务模式为 {SKILLS[data.mode]}。请按该 Skill 处理以下问题。\n\n{data.message}",
        "final_answer_mode": "delta",
    }
    if conversation_id is not None:
        body["conversation_id"] = conversation_id
    client: httpx.AsyncClient = request.app.state.nexent_http
    try:
        upstream = await client.send(
            client.build_request(
                "POST",
                f"{address}/api/nb/v1/chat/run",
                json=body,
                headers={"Authorization": f"Bearer {api_key}", "Accept": "text/event-stream", "Idempotency-Key": str(uuid4())},
            ),
            stream=True,
        )
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        logger.warning("Nexent 调用失败，类型=%s", type(exc).__name__)
        raise HTTPException(502, "Nexent 暂时无法连接。") from exc

    if upstream.status_code != 200 or upstream.headers.get("content-type", "").partition(";")[0].strip().lower() != "text/event-stream":
        await upstream.aclose()
        if upstream.status_code == 429:
            raise HTTPException(429, "研究请求过多，请稍后重试。")
        if upstream.status_code == 409:
            raise HTTPException(409, "该会话仍在运行，请稍后重试。")
        if upstream.status_code == 404 and data.session:
            raise HTTPException(400, "会话无法继续，请新建会话。")
        logger.warning("Nexent 未建立对话流，状态码=%s", upstream.status_code)
        raise HTTPException(502, "Nexent 未能建立对话，请检查服务配置。")

    header_id = upstream.headers.get("conversation_id", "")
    if re.fullmatch(r"[1-9][0-9]{0,18}", header_id):
        conversation_id = int(header_id)

    return StreamingResponse(
        _website_stream(upstream, data, secret, agent_name, conversation_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
