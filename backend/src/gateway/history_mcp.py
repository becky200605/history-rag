"""财政史共享知识库的只读 MCP 服务。"""

import logging
import os
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, Literal
from urllib.parse import quote, urlencode, urlsplit

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from src.community.knowledge_base.citations import resolve_result_citation_context
from src.community.knowledge_base.retriever import get_retriever
from src.config.knowledge_base_config import get_knowledge_base_config
from src.gateway.fiscal_analysis import Amount, FiscalResult, FiscalValue, compare_fiscal_values, verify_fiscal_total
from src.gateway.history_sources import GraphSearchResult, HistoryAsset, fetch_history_source

logger = logging.getLogger(__name__)


class HistoryEvidence(BaseModel):
    evidence_id: str
    title: str
    text: str
    url: str
    original_url: str
    page_no: int | None = None
    pdf_page_no: int | None = None
    paragraph_no: int | None = None
    asset_id: str | None = None


class HistorySearchResponse(BaseModel):
    results: list[HistoryEvidence]
    search_mode: Literal["vector", "keyword"] = "vector"
    warning: str | None = None


def _build_evidence(result: dict, website_origin: str) -> HistoryEvidence | None:
    metadata = result.get("metadata", {})
    excerpt = str(result.get("content") or "").strip()
    if not excerpt or metadata.get("scope") not in (None, "", "global"):
        return None
    if metadata.get("origin_scope") not in (None, "", "global"):
        return None

    citation = resolve_result_citation_context(result, thread_id=None, user_id=None)
    # 旧索引可能把解析产物写进源文件字段，随后还有可用的原始文件名。
    filename = next(
        (
            name
            for name in (metadata.get("origin_filename"), metadata.get("structured_source_filename"), result.get("filename"))
            if isinstance(name, str)
            and name not in {"", ".", ".."}
            and "/" not in name
            and "\\" not in name
            and not name.lower().endswith(".structured.json")
        ),
        None,
    )
    if filename is None:
        return None

    page_no = citation["citation_page_no"]
    pdf_page_no = citation["citation_pdf_page_no"]
    paragraph_no = citation["citation_paragraph_no"]
    is_pdf = filename.lower().endswith(".pdf")
    if is_pdf and result.get("source_type") == "pdf" and pdf_page_no is None:
        # 旧版 PDF 索引中的 page 从 0 开始。
        page_index = citation["citation_page"]
        if page_index is not None and page_index >= 0:
            pdf_page_no = page_index + 1

    original_url = f"{website_origin}/api/knowledge/docs/{quote(filename, safe='')}"
    if is_pdf and pdf_page_no:
        original_url += f"#page={pdf_page_no}"

    citation_url = original_url
    if is_pdf and result.get("source_type") == "structured" and (page_no or pdf_page_no):
        location = {
            "filename": filename,
            "page_no": page_no,
            "pdf_page_no": pdf_page_no,
            "paragraph_no": paragraph_no,
            "original_url": original_url,
        }
        params = urlencode({key: value for key, value in location.items() if value is not None})
        citation_url = f"{website_origin}/workspace/knowledge/view?{params}"

    # 用原文位置和片段标识证据，重复检索不会改变 ID。
    identity = f"{filename}\n{page_no}\n{pdf_page_no}\n{paragraph_no}\n{excerpt}"
    asset_id = metadata.get("asset_id")
    return HistoryEvidence(
        evidence_id=sha256(identity.encode("utf-8")).hexdigest()[:24],
        title=citation["citation_title"],
        text=excerpt,
        url=citation_url,
        original_url=original_url,
        page_no=page_no,
        pdf_page_no=pdf_page_no,
        paragraph_no=paragraph_no,
        asset_id=asset_id if isinstance(asset_id, str) else None,
    )


def create_history_mcp() -> FastMCP | None:
    """根据站点地址启用内部 MCP 端点。"""
    website_origin = os.getenv("HISTORY_MCP_WEBSITE_ORIGIN", "").strip().rstrip("/")
    if not website_origin:
        return None
    parsed = urlsplit(website_origin)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None or parsed.path or parsed.query or parsed.fragment:
        raise ValueError("HISTORY_MCP_WEBSITE_ORIGIN 必须是网站的 HTTP(S) 源地址")

    server = FastMCP(
        "history-rag",
        instructions="检索共享财政史资料。引用时优先使用引用标记，也可使用证据自带的 url。证据不足时明确说明。",
        host="0.0.0.0",
        streamable_http_path="/history-mcp",
        stateless_http=True,
        json_response=True,
    )

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    async def search_history_evidence(
        query: Annotated[str, Field(min_length=1, max_length=500, description="财政史检索问题")],
        limit: Annotated[int, Field(ge=1, le=10, description="返回的证据条数上限")] = 5,
    ) -> HistorySearchResponse:
        """从腾讯云上的现有历史资料向量集合检索可核验的证据。使用引用标记或返回的 url 引用原文。"""
        query = query.strip()
        if not query:
            raise ToolError("检索问题不能为空")
        config = get_knowledge_base_config()
        if not config.enabled or config.qdrant.mode != "server" or not config.qdrant.url:
            raise ToolError("现有远程向量库未配置，请检查历史知识库的 Qdrant 配置")

        search_mode: Literal["vector", "keyword"] = "vector"
        warning = None
        try:
            results = await run_in_threadpool(get_retriever().search_qdrant, query, top_k=limit, shared_only=True)
        except Exception as exc:
            logger.warning("财政史向量检索失败，异常类型为 %s", type(exc).__name__)
            try:
                results = await run_in_threadpool(get_retriever().search, query, scopes=["global"])
            except Exception as keyword_error:
                logger.warning("财政史关键词检索失败，异常类型为 %s", type(keyword_error).__name__)
                raise ToolError("财政史向量检索和共享史料关键词检索均不可用") from keyword_error
            search_mode = "keyword"
            warning = "向量检索暂不可用，已使用共享史料关键词索引，覆盖范围可能受限。"

        evidence = {}
        for result in results:
            item = _build_evidence(result, website_origin)
            if item is not None:
                evidence.setdefault(item.evidence_id, item)
        logger.info("财政史 MCP 检索完成，返回证据数=%d", len(evidence))
        if search_mode == "keyword" and not evidence:
            warning = "向量检索暂不可用，共享史料关键词索引也未找到可引用的证据。"
        return HistorySearchResponse(results=list(evidence.values())[:limit], search_mode=search_mode, warning=warning)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def calculate_fiscal_comparison(
        baseline: FiscalValue,
        target: FiscalValue,
        operation: Literal["difference", "growth_percent", "ratio"] = "difference",
    ) -> FiscalResult:
        """比较两个有原文单元格定位的财政读数。返回公式、操作数和口径冲突。"""
        return compare_fiscal_values(baseline, target, operation)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def verify_fiscal_table(
        components: Annotated[list[FiscalValue], Field(min_length=1, max_length=100)],
        reported: FiscalValue,
        components_are_disjoint: bool,
        tolerance: Annotated[Amount, Field(ge=0)] = Decimal(0),
    ) -> FiscalResult:
        """重算同一时期的互斥分项并与原表合计核对。未确认互斥时请传 false。"""
        return verify_fiscal_total(components, reported, tolerance, components_are_disjoint)

    if os.getenv("HISTORY_ASSET_BASE_URL", "").strip():

        @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
        async def get_history_asset(
            asset_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,120}$")],
            version: Annotated[int | None, Field(ge=1)] = None,
        ) -> HistoryAsset:
            """用已有的资产 ID 查阅成员 A 提供的史料和标准表，保留单元格原文定位。"""
            if asset_id in {".", ".."}:
                raise ToolError("资产 ID 无效。")
            params = {"version": version} if version is not None else None
            return await fetch_history_source("HISTORY_ASSET", f"/api/assets/{quote(asset_id, safe='')}", HistoryAsset, params)

    if os.getenv("HISTORY_GRAPH_BASE_URL", "").strip():

        @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
        async def search_history_graph(
            query: Annotated[str, Field(min_length=1, max_length=500)],
            limit: Annotated[int, Field(ge=1, le=10)] = 5,
        ) -> GraphSearchResult:
            """向成员 B 的联合检索服务查询图谱事实及其原文证据。"""
            return await fetch_history_source("HISTORY_GRAPH", "/api/evidence/search", GraphSearchResult, {"q": query, "limit": limit})

    return server
