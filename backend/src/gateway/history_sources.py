"""成员 A、B 服务的只读接口及返回字段。"""

import logging
import os
from typing import Annotated

import httpx
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field, HttpUrl, ValidationError

from src.gateway.fiscal_analysis import FiscalMeasure

logger = logging.getLogger(__name__)


class AssetCell(BaseModel):
    row: str
    column: str
    value: str | None
    evidence_id: str
    url: HttpUrl
    measure: FiscalMeasure | None = None


class HistoryAsset(BaseModel):
    asset_id: str
    title: str
    url: HttpUrl
    text: str | None = None
    version: int | None = None
    cells: list[AssetCell] = Field(default_factory=list)


class GraphEvidence(BaseModel):
    evidence_id: str
    title: str
    text: str
    url: HttpUrl
    subject: str
    predicate: str
    object: str
    qualifiers: dict = Field(default_factory=dict)
    release_id: str | None = None


class GraphSearchResult(BaseModel):
    results: Annotated[list[GraphEvidence], Field(max_length=10)]


async def fetch_history_source[Result: BaseModel](env_prefix: str, path: str, schema: type[Result], params: dict[str, str | int] | None = None) -> Result:
    address = os.getenv(f"{env_prefix}_BASE_URL", "").strip().rstrip("/")
    if not address:
        raise ToolError("此资料服务尚未配置，请继续使用已有史料证据并说明缺少的数据。")
    token = os.getenv(f"{env_prefix}_TOKEN", "").strip()
    headers = {"Authorization": f"Bearer {token}"} if token else None
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5)) as client:
            response = await client.get(f"{address}{path}", params=params, headers=headers)
            if response.status_code == 404:
                raise ToolError("未找到对应的资产或证据。")
            response.raise_for_status()
            return schema.model_validate_json(response.content)
    except (httpx.HTTPError, httpx.InvalidURL, ValidationError) as exc:
        logger.warning("财政史资料服务失败，服务=%s 异常类型=%s", env_prefix, type(exc).__name__)
        raise ToolError("资料服务暂时不可用，请保留已取得的证据并说明缺项。") from exc
