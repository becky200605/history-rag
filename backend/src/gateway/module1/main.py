"""Nexent API-to-MCP contract for fiscal archive module one.

Mounted at /api/module1 by the existing Gateway. Existing knowledge routes are reused.
"""
from __future__ import annotations

import os
from decimal import Decimal, localcontext
from hashlib import sha256
from typing import Annotated, Any, Literal
from urllib.parse import quote, urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .models import Measure, ReconcileRequest, Source, amount
from .original import dispatch, gateway, filename
from .store import get, list_assets, put
from .table_parser import extract_cells

from .access import require_reader, require_writer

app = FastAPI(title="财政历史档案模块一 MCP 工具", version="0.2.0")


@app.get("/asset-console", include_in_schema=False)
def asset_console():
    from pathlib import Path
    from fastapi.responses import FileResponse

    return FileResponse(Path(__file__).resolve().parents[3] / "deploy" / "module1" / "asset-console.html", media_type="text/html")


def require(asset_id: str, kind: str | None = None, version: int | None = None) -> dict:
    item = get(asset_id, version)
    if not item or (kind and item["kind"] != kind):
        raise HTTPException(404, "资产或版本不存在")
    return item


def save(kind: str, payload: dict, document_id: str | None, actor: str,
         reason: str, asset_id: str | None = None,
         expected_version: int | None = None) -> dict:
    try:
        return put(kind, payload, document_id, actor, reason,
                   asset_id, expected_version)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


# Eleven existing knowledge capabilities mapped to the original Gateway routes.
LEGACY_TOOLS = {
    "ingest_files": "上传财政史料文件到原仓库知识库，逐份返回处理结果",
    "get_ingestion_status": "查询文档解析与索引状态",
    "manage_document": "重新解析、重建索引或删除原仓库文档",
    "extract_book_metadata": "从原仓库重新生成文献编目候选",
    "review_book_metadata": "修订原仓库文献编目字段",
    "get_book_outline": "读取文献目录与章节定位",
    "get_structured_page": "读取原仓库结构化页面和段落",
    "translate_page": "调用原仓库段落翻译服务",
    "book_search": "在原仓库可检索书目中先选书",
    "knowledge_search": "在原仓库知识库检索史料证据",
    "knowledge_locate": "按页码和段落回查原仓库史料",
}

class UploadItem(BaseModel):
    filename: str
    content_base64: str
    content_type: str = "application/pdf"


class UploadInput(BaseModel):
    files: list[UploadItem] = Field(min_length=1)
    folder_path: str | None = None
    language_hint: str | None = None
    layout_hint: str | None = None
    document_type_hint: str | None = None
    on_duplicate: Literal["skip", "store"] = "skip"


class FilenameInput(BaseModel):
    filename: str


class StatusInput(BaseModel):
    filename: str | None = None


class ManageInput(BaseModel):
    filename: str
    action: Literal["reparse", "reindex", "build-index", "delete"]


class MetadataInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str
    type: str | None = None
    folder: str | None = None
    categories: list[str] | None = None
    eras: list[str] | None = None
    regions: list[str] | None = None
    keywords: list[str] | None = None
    summary: str | None = None
    author: str | None = None
    publisher: str | None = None
    language_hint: str | None = None
    layout_hint: str | None = None
    document_type_hint: str | None = None


class StructuredPageInput(FilenameInput):
    page_no: int | None = Field(default=None, ge=1)
    pdf_page_no: int | None = Field(default=None, ge=1)


class TranslationBlock(BaseModel):
    key: str
    text: str


class TranslateInput(FilenameInput):
    paragraphs: list[TranslationBlock] = Field(min_length=1)
    source_language_hint: str | None = None


class BookSearchInput(BaseModel):
    query: str
    knowledge_folders: list[str] = []


class KnowledgeSearchInput(BaseModel):
    query: str
    doc_ids: list[str] | None = None
    folder_path: list[str] | None = None


class LocateInput(BaseModel):
    doc_id: str | None = None
    filename: str | None = None
    page_no: int | None = Field(default=None, ge=1)
    pdf_page_no: int | None = Field(default=None, ge=1)
    paragraph_no: int | None = Field(default=None, ge=1)


LEGACY_INPUTS = {
    "ingest_files": UploadInput,
    "get_ingestion_status": StatusInput,
    "manage_document": ManageInput,
    "extract_book_metadata": FilenameInput,
    "review_book_metadata": MetadataInput,
    "get_book_outline": FilenameInput,
    "get_structured_page": StructuredPageInput,
    "translate_page": TranslateInput,
    "book_search": BookSearchInput,
    "knowledge_search": KnowledgeSearchInput,
    "knowledge_locate": LocateInput,
}


def register_legacy(name: str, description: str) -> None:
    async def call(request, http: Request) -> dict:
        if name in {"ingest_files", "manage_document", "extract_book_metadata", "review_book_metadata"}:
            require_writer(http)
        return await dispatch(name, request.model_dump(exclude_none=True))
    call.__name__ = name
    call.__annotations__["request"] = LEGACY_INPUTS[name]
    app.add_api_route("/original/" + name.replace("_", "-"), call, methods=["POST"],
                      operation_id=name, summary=description, tags=["fiscal-archive"])


for _name, _description in LEGACY_TOOLS.items():
    register_legacy(_name, _description)


class Change(BaseModel):
    asset_id: str | None = None
    expected_version: int | None = None
    document_id: str | None = None
    actor: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    payload: dict[str, Any]


class IdRequest(BaseModel):
    asset_id: str
    version: int | None = Field(default=None, ge=1)


class FolderProposal(BaseModel):
    moves: list[dict[str, str]] = Field(min_length=1)
    actor: str


@app.post("/folders/preview", operation_id="preview_folder_reorganization", tags=["fiscal-archive"])
def preview_folder_reorganization(req: FolderProposal, actor: Annotated[str, Depends(require_writer)]) -> dict:
    for move in req.moves:
        if not all(k in move for k in ("filename", "from_folder", "to_folder")):
            raise HTTPException(422, "每条移动须有 filename、from_folder、to_folder")
        filename(move["filename"])
    return save("folder_proposal", {"moves": req.moves, "state": "pending"},
                None, actor, "生成目录调整预览")


@app.post("/folders/commit", operation_id="commit_folder_reorganization", tags=["fiscal-archive"])
async def commit_folder_reorganization(req: IdRequest, actor: Annotated[str, Depends(require_writer)]) -> dict:
    proposal = require(req.asset_id, "folder_proposal")
    if proposal["payload"]["state"] != "pending" or req.version != proposal["version"]:
        raise HTTPException(409, "需要当前待确认版本的预览")
    listing = await gateway("GET", "/uploads/list", params={"include_descendants": True})
    current = {item.get("filename"): item.get("folder") or ""
               for item in listing.get("files", [])}
    for move in proposal["payload"]["moves"]:
        if move["filename"] not in current or current[move["filename"]] != move["from_folder"]:
            raise HTTPException(409, f"目录已变化，请重新预览：{move['filename']}")
    results = []
    applied = []
    try:
        for move in proposal["payload"]["moves"]:
            actual = filename(move["filename"])
            result = await gateway("PATCH", "/uploads/" + actual + "/metadata",
                                   json={"folder": move["to_folder"]})
            applied.append(move)
            results.append({"filename": move["filename"], "result": result})
    except HTTPException as exc:
        rollback_errors = []
        for move in reversed(applied):
            try:
                await gateway("PATCH", "/uploads/" + filename(move["filename"]) + "/metadata",
                              json={"folder": move["from_folder"]})
            except HTTPException as rollback_exc:
                rollback_errors.append({"filename": move["filename"], "error": str(rollback_exc.detail)})
        raise HTTPException(502, {"failed": str(exc.detail), "rollback_errors": rollback_errors}) from exc
    # Record success only after the actual source operation succeeds.
    saved = save("folder_proposal", {**proposal["payload"], "state": "applied",
                                    "upstream_result": results}, None,
                 actor, "逐条确认后执行目录调整", req.asset_id, req.version)
    return saved


@app.post("/paragraph/correct", operation_id="correct_paragraph", tags=["fiscal-archive"])
def correct_paragraph(req: Change, actor: Annotated[str, Depends(require_writer)]) -> dict:
    if not req.payload.get("source") or not req.payload.get("corrected_text"):
        raise HTTPException(422, "需提供原文位置和修订文本")
    if req.asset_id:
        previous = require(req.asset_id, "paragraph")
        req.payload.setdefault("recognized_original", previous["payload"].get("recognized_original"))
    else:
        if "recognized_original" not in req.payload:
            raise HTTPException(422, "首次修订需提供识别原值")
    return save("paragraph", req.payload, req.document_id, actor, req.reason,
                req.asset_id, req.expected_version)


class TableCell(BaseModel):
    cell_id: str
    row: int = Field(ge=0)
    column: int = Field(ge=0)
    rowspan: int = Field(default=1, ge=1)
    colspan: int = Field(default=1, ge=1)
    raw: str | None = None
    normalized: str | None = None
    row_header: list[str] = []
    column_header: list[str] = []
    unit: str | None = None
    unit_source: Source | None = None
    source: Source
    footnote_ids: list[str] = []
    verification: Literal["unverified", "partial", "verified"] = "unverified"
    measure: Measure | None = None


class TableInput(BaseModel):
    document_id: str
    title: str
    cells: list[TableCell] = []
    raw_table: str | None = None
    source: Source
    actor: str
    footnotes: list[dict] = []
    continuation_of: str | None = None

    @model_validator(mode="after")
    def unique_cells(self):
        ids = [c.cell_id for c in self.cells]
        positions = [(c.row, c.column) for c in self.cells]
        if len(ids) != len(set(ids)) or len(positions) != len(set(positions)):
            raise ValueError("单元格标识及行列位置须唯一")
        return self


@app.post("/tables/structure", operation_id="parse_table_structure", tags=["fiscal-archive"])
def parse_table_structure(req: TableInput, actor: Annotated[str, Depends(require_writer)]) -> dict:
    """Register a checked parser output as a cell-level table, retaining sources."""
    if req.source.document_id != req.document_id:
        raise HTTPException(422, "表格来源文献不一致")
    if not req.cells:
        if not req.raw_table:
            raise HTTPException(422, "需要解析所得表格 HTML/Markdown 或人工录入的单元格")
        try:
            req.cells = [TableCell.model_validate(cell) for cell in
                         extract_cells(req.raw_table, req.source.model_dump())]
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    req.actor = actor
    table = save("table", req.model_dump(), req.document_id, actor, "登记表格结构")
    for cell in req.cells:
        if not cell.unit or not cell.row_header or not cell.column_header:
            save("quality_issue", {
                "asset_id": table["asset_id"], "cell_id": cell.cell_id,
                "state": "open", "processing": "completed", "verification": "unverified",
                "availability": "restricted", "source": cell.source.model_dump(),
                "reason": "单位或表头缺失", "evidence": "自动结构检查",
            }, req.document_id, "system", "结构化表格质量检查")
    return table


@app.post("/tables/correct", operation_id="correct_table_structure", tags=["fiscal-archive"])
def correct_table_structure(req: Change, actor: Annotated[str, Depends(require_writer)]) -> dict:
    if not req.asset_id or req.expected_version is None:
        raise HTTPException(422, "修改表格必须指定资产和预期版本")
    old = require(req.asset_id, "table")
    merged = {**old["payload"], **req.payload}
    validated = TableInput.model_validate({**merged, "actor": actor})
    return save("table", validated.model_dump(), old["document_id"],
                actor, req.reason, req.asset_id, req.expected_version)


class CellQuery(BaseModel):
    table_id: str
    cell_id: str
    version: int | None = None


@app.post("/tables/cell-context", operation_id="get_cell_context", tags=["fiscal-archive"])
def get_cell_context(req: CellQuery) -> dict:
    table = require(req.table_id, "table", req.version)
    cell = next((c for c in table["payload"]["cells"] if c["cell_id"] == req.cell_id), None)
    if cell is None:
        raise HTTPException(404, "单元格不存在")
    notes = [n for n in list_assets("explanatory_note")
             if req.table_id in n["payload"].get("table_ids", [])]
    semantics = [n for n in list_assets("cell_semantics")
                 if n["payload"].get("table_id") == req.table_id
                 and n["payload"].get("cell_id") == req.cell_id]
    return {"table_id": req.table_id, "table_version": table["version"],
            "title": table["payload"]["title"], "cell": cell,
            "explanatory_notes": notes, "cell_semantics": semantics[:1],
            "source": cell["source"], "superseded": table["superseded"]}


@app.post("/tables/reconcile", operation_id="reconcile_table_total", tags=["fiscal-archive"])
def reconcile_table_total(req: ReconcileRequest) -> dict:
    if not req.included_terms_confirmed or not req.unit.strip():
        return {"status": "unverifiable", "reason": "分项范围或单位尚未确认"}
    inputs = [*req.terms, req.reported_total]
    seen = set()
    for term in inputs:
        source = term.source
        identities = []
        if term.cell_id:
            identities.append(("id", term.cell_id))
        if source.bbox:
            identities.append(("bbox", tuple(source.bbox)))
        if not identities:
            identities.append(("label", term.name.strip()))
        keys = {(source.document_id, source.page, *identity) for identity in identities}
        if seen & keys:
            return {"status": "unverifiable", "reason": "分项或原载合计重复引用了同一单元格"}
        seen.update(keys)
    measures = [term.measure for term in inputs if term.measure is not None]
    if measures and (len(measures) < len(inputs) or any(m != measures[0] or m.unit != req.unit for m in measures)):
        return {"status": "unverifiable", "reason": "分项与合计的财政口径缺失或不一致"}
    with localcontext(prec=50):
        calculated = sum((amount(t.value) for t in req.terms), Decimal(0))
        reported = amount(req.reported_total.value)
        difference = reported - calculated
    return {"status": "match" if calculated == reported else "difference_pending_review",
            "calculated_total": str(calculated), "reported_total": str(reported),
            "difference": str(difference), "unit": req.unit,
            "rounding_rule": req.rounding_rule,
            "component_sources": [t.source.model_dump() for t in req.terms],
            "total_source": req.reported_total.source.model_dump()}


@app.post("/images/extract", operation_id="extract_image_assets", tags=["fiscal-archive"])
def extract_image_assets(req: Change, actor: Annotated[str, Depends(require_writer)]) -> dict:
    """Register image regions already extracted by the source parser."""
    if not req.document_id or not req.payload.get("source") or not req.payload.get("regions"):
        raise HTTPException(422, "需提供文献、来源页与已解析的图片区域")
    return save("image", req.payload, req.document_id, actor, req.reason,
                req.asset_id, req.expected_version)


@app.post("/images/link-context", operation_id="link_image_context", tags=["fiscal-archive"])
def link_image_context(req: Change, actor: Annotated[str, Depends(require_writer)]) -> dict:
    if not req.asset_id or req.expected_version is None:
        raise HTTPException(422, "需指定图片资产和版本")
    old = require(req.asset_id, "image")
    return save("image", {**old["payload"], **req.payload}, old["document_id"],
                actor, req.reason, req.asset_id, req.expected_version)


class IssueQuery(BaseModel):
    document_id: str | None = None
    state: str | None = None


@app.post("/quality/issues", operation_id="list_quality_issues", tags=["fiscal-archive"])
def list_quality_issues(req: IssueQuery) -> dict:
    issues = list_assets("quality_issue", req.document_id)
    if req.state:
        issues = [i for i in issues if i["payload"].get("state") == req.state]
    return {"issues": issues}


@app.post("/quality/resolve", operation_id="resolve_quality_issue", tags=["fiscal-archive"])
def resolve_quality_issue(req: Change, actor: Annotated[str, Depends(require_writer)]) -> dict:
    allowed = {"corrected", "kept_original", "unverifiable"}
    if not req.payload.get("state") in allowed or not req.payload.get("evidence"):
        raise HTTPException(422, "需提供处理结论及依据")
    if req.asset_id:
        old = require(req.asset_id, "quality_issue")
        if req.expected_version is None:
            raise HTTPException(422, "更新问题必须指定版本")
        payload = {**old["payload"], **req.payload}
        document_id = old["document_id"]
    else:
        payload = req.payload
        document_id = req.document_id
    return save("quality_issue", payload, document_id, actor, req.reason,
                req.asset_id, req.expected_version)


@app.post("/assets/revise", operation_id="commit_asset_revision", tags=["fiscal-archive"])
def commit_asset_revision(req: Change, actor: Annotated[str, Depends(require_writer)]) -> dict:
    if not req.asset_id or req.expected_version is None:
        raise HTTPException(422, "修订必须指定资产及预期版本")
    old = require(req.asset_id)
    if not req.payload.get("source"):
        raise HTTPException(422, "修订必须包含原文位置或核验依据")
    return save(old["kind"], {**old["payload"], **req.payload},
                old["document_id"], actor, req.reason,
                req.asset_id, req.expected_version)


@app.post("/assets/version", operation_id="get_asset_revision", tags=["fiscal-archive"])
def get_asset_revision(req: IdRequest) -> dict:
    return require(req.asset_id, version=req.version)


class AssetQuery(BaseModel):
    asset_id: str | None = None
    version: int | None = Field(default=None, ge=1)
    document_id: str | None = None
    kind: str | None = None
    verification: str | None = None
    limit: int = Field(default=50, ge=1, le=500)


@app.post("/assets/query", operation_id="query_asset", tags=["fiscal-archive"])
def query_asset(req: AssetQuery) -> dict:
    if req.asset_id:
        return {"assets": [require(req.asset_id, version=req.version)]}
    return {"assets": list_assets(req.kind, req.document_id, req.limit, verification=req.verification)}


class CellSemantics(BaseModel):
    table_id: str
    cell_id: str
    original_symbol: str | None = None
    recognized: str | None = None
    state: Literal["value", "zero", "blank", "dash", "ellipsis", "unreadable", "ocr_failed"]
    cause: str | None = None
    meaning: str | None = None
    meaning_source: Source | None = None
    source: Source
    actor: str

    @model_validator(mode="after")
    def validate_meaning(self):
        if self.meaning and not self.meaning_source:
            raise ValueError("解释符号须关联凡例或原文依据")
        return self


@app.post("/cells/semantics", operation_id="record_cell_semantics", tags=["fiscal-archive"])
def record_cell_semantics(req: CellSemantics, actor: Annotated[str, Depends(require_writer)]) -> dict:
    table = require(req.table_id, "table")
    if not any(c["cell_id"] == req.cell_id for c in table["payload"]["cells"]):
        raise HTTPException(404, "表格中没有该单元格")
    old = next((a for a in list_assets("cell_semantics")
                if a["payload"].get("table_id") == req.table_id
                and a["payload"].get("cell_id") == req.cell_id), None)
    return save("cell_semantics", req.model_dump(), table["document_id"],
                actor, "登记原符号与解释", old["asset_id"] if old else None,
                old["version"] if old else None)


class ExplanatoryNote(BaseModel):
    text: str
    source: Source
    table_ids: list[str] = Field(min_length=1)
    excluded_table_ids: list[str] = []
    scope: str
    actor: str


@app.post("/tables/explanatory-note", operation_id="link_explanatory_note", tags=["fiscal-archive"])
def link_explanatory_note(req: ExplanatoryNote, actor: Annotated[str, Depends(require_writer)]) -> dict:
    for table_id in req.table_ids:
        require(table_id, "table")
    if not set(req.excluded_table_ids).issubset(set(req.table_ids)):
        raise HTTPException(422, "排除项必须属于原适用表格集合")
    payload = req.model_dump()
    payload["table_ids"] = [x for x in req.table_ids if x not in req.excluded_table_ids]
    return save("explanatory_note", payload, req.source.document_id,
                actor, "建立凡例适用范围")


class ScanLink(BaseModel):
    edition_id: str
    bibliographic_evidence: dict[str, str]
    scans: list[dict[str, str]] = Field(min_length=2)
    page_mappings: list[dict[str, Any]] = []
    actor: str


@app.post("/editions/link-scans", operation_id="link_scans_and_pages", tags=["fiscal-archive"])
def link_scans_and_pages(req: ScanLink, actor: Annotated[str, Depends(require_writer)]) -> dict:
    required = ("title", "publisher", "edition")
    if any(not req.bibliographic_evidence.get(k) for k in required):
        raise HTTPException(422, "需先核对书名、出版信息和版次")
    for mapping in req.page_mappings:
        if not all(k in mapping for k in ("source_scan", "source_pdf_page", "target_scan", "target_pdf_page")):
            raise HTTPException(422, "互补页须分别保留两份扫描件的实际 PDF 页码")
    return save("scan_edition", req.model_dump(), req.edition_id,
                actor, "人工确认同一版本扫描件")


class DualValue(BaseModel):
    field: str
    original: str
    normalized_candidate: str | None = None
    conversion_rule: str | None = None
    confirmed: bool = False
    source: Source
    actor: str


@app.post("/assets/dual-value", operation_id="save_dual_value", tags=["fiscal-archive"])
def save_dual_value(req: DualValue, actor: Annotated[str, Depends(require_writer)]) -> dict:
    if req.confirmed and (not req.normalized_candidate or not req.conversion_rule):
        raise HTTPException(422, "确认规范值须提供候选值和转换依据")
    return save("dual_value", req.model_dump(), req.source.document_id,
                actor, "保存原始与规范表达")


@app.get("/api/assets/{asset_id}", include_in_schema=False, dependencies=[Depends(require_reader)])
async def read_history_asset(asset_id: str, request: Request, version: Annotated[int | None, Query(ge=1)] = None) -> dict:
    asset = require(asset_id, version=version)
    payload = asset["payload"]
    if not payload.get("source"):
        raise HTTPException(422, "资产缺少原文位置")
    origin = os.getenv("HISTORY_MCP_WEBSITE_ORIGIN", "").strip().rstrip("/") or str(request.base_url).rstrip("/")
    catalog = None
    async def resolve_document(doc_id):
        nonlocal catalog
        if catalog is None:
            result = await gateway("GET", "/debug/books")
            catalog = {book["doc_id"]: book["filename"] for book in result.get("books", [])
                       if book.get("doc_id") and book.get("filename")}
        filename = catalog.get(doc_id)
        if not filename:
            raise HTTPException(422, "资产来源缺少可访问的原文地址")
        return f"{origin}/api/knowledge/docs/{quote(filename, safe='')}"

    async def source_url(source):
        if url := source.get("url"):
            parsed = urlsplit(url)
            if parsed.scheme in {"http", "https"} and parsed.hostname and parsed.username is None:
                return url
            raise HTTPException(422, "原文地址须为可访问的 HTTP(S) 地址")
        return f"{await resolve_document(source['document_id'])}#page={source['page']}"

    url = await source_url(payload["source"])
    cells = []
    for cell in payload.get("cells", []):
        value = None
        if cell.get("verification") == "verified":
            original = cell.get("normalized") or cell.get("raw")
            if original is not None:
                try:
                    value = str(amount(original))
                except HTTPException:
                    pass
        identity = f"{asset_id}:{asset['version']}:{cell['cell_id']}"
        cells.append({
            "row": str(cell["row"]), "column": str(cell["column"]), "value": value,
            "evidence_id": sha256(identity.encode()).hexdigest(),
            "url": await source_url(cell["source"]), "measure": cell.get("measure"),
        })
    return {"asset_id": asset_id, "title": payload.get("title") or asset["document_id"] or asset["kind"],
            "url": url, "text": payload.get("text") or payload.get("caption"),
            "version": asset["version"], "cells": cells}


@app.get("/health", include_in_schema=False)
def health() -> dict:
    return {"status": "ok", "storage": "module1 sqlite", "source": "embedded knowledge routes"}
