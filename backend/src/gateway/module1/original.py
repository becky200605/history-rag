"""In-process adapter to the existing Gateway knowledge routes."""
from __future__ import annotations

import base64
import binascii
import hashlib
import os
from urllib.parse import quote

import httpx
from fastapi import HTTPException
from .store import find_digest, record_digest


BASE = "/api/knowledge"


def filename(value: object) -> str:
    name = str(value or "")
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        raise HTTPException(422, "需要有效的单个文件名")
    return quote(name, safe="")


_gateway_app = None


def bind_gateway_app(app):
    """Bind the enclosing FastAPI application after its routers are registered."""
    global _gateway_app
    _gateway_app = app


async def gateway(method: str, path: str, *, params: dict | None = None,
                  json: dict | None = None, files=None, data=None):
    if _gateway_app is None:
        raise HTTPException(503, "Module one has not been mounted in the Gateway")
    transport = httpx.ASGITransport(app=_gateway_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway.internal", timeout=120) as client:
        response = await client.request(method, BASE + path, params=params, json=json,
                                        files=files, data=data)
    if response.status_code >= 400:
        raise HTTPException(response.status_code, {"source_status": response.status_code,
                                                    "detail": response.text[:500]})
    return response.json()

async def dispatch(name: str, data: dict) -> dict:
    if name == "ingest_files":
        supplied = data.get("files") or []
        if not supplied:
            raise HTTPException(422, "files 必须包含 filename 和 content_base64")
        results = []
        # Existing route aborts a batch on one failure; isolate each file here.
        for item in supplied:
            try:
                filename(item.get("filename"))
                content = base64.b64decode(item["content_base64"], validate=True)
                if len(content) > 32 * 1024 * 1024:
                    raise ValueError("单份资料超过 32 MiB")
                digest = hashlib.sha256(content).hexdigest()
                duplicate = find_digest(digest)
                if duplicate and data.get("on_duplicate", "skip") == "skip":
                    results.append({"filename": item["filename"], "sha256": digest,
                                    "status": "duplicate_skipped", "existing_filename": duplicate})
                    continue
                result = await gateway("POST", "/uploads",
                                       files={"files": (item["filename"], content,
                                                        item.get("content_type", "application/octet-stream"))},
                                       data={k: str(v) for k, v in data.items()
                                             if k in {"language_hint", "layout_hint", "document_type_hint", "folder_path"}
                                             and v is not None})
                if not result.get("success") or not any(
                    uploaded.get("filename") == item["filename"] for uploaded in result.get("files", [])
                ):
                    results.append({"filename": item["filename"], "sha256": digest,
                                    "status": "failed", "error": "Source upload did not accept the file"})
                    continue
                record_digest(digest, item["filename"])
                results.append({"filename": item["filename"], "sha256": digest,
                                "status": "submitted", "upstream": result})
            except (KeyError, binascii.Error, ValueError, HTTPException) as exc:
                results.append({"filename": item.get("filename", ""), "status": "failed",
                                "error": str(exc)[:500]})
        return {"files": results}
    if name == "get_ingestion_status":
        result = await gateway("GET", "/uploads/list", params={"include_descendants": True})
        if target := data.get("filename"):
            result["files"] = [f for f in result.get("files", []) if f.get("filename") == target]
            result["count"] = len(result["files"])
        return result
    if name == "manage_document":
        action = data.get("action")
        if action not in {"reparse", "reindex", "build-index", "delete"}:
            raise HTTPException(422, "action 应为 reparse/reindex/build-index/delete")
        path = "/uploads/" + filename(data.get("filename"))
        return await gateway("DELETE" if action == "delete" else "POST",
                             path + ("" if action == "delete" else "/" + action))
    if name == "extract_book_metadata":
        return await gateway("POST", "/uploads/" + filename(data.get("filename")) + "/metadata/regenerate")
    if name == "review_book_metadata":
        fields = {k: v for k, v in data.items() if k not in {"filename", "confirmed", "evidence"}}
        return await gateway("PATCH", "/uploads/" + filename(data.get("filename")) + "/metadata", json=fields)
    if name == "get_book_outline":
        return await gateway("GET", "/docs/" + filename(data.get("filename")) + "/outline")
    if name == "get_structured_page":
        if not (data.get("page_no") or data.get("pdf_page_no")):
            raise HTTPException(422, "需要 page_no 或 pdf_page_no")
        return await gateway("GET", "/docs/" + filename(data.get("filename")) + "/structured-page",
                             params={k: data[k] for k in ("page_no", "pdf_page_no") if data.get(k)})
    if name == "translate_page":
        return await gateway("POST", "/docs/" + filename(data.get("filename")) + "/translate-blocks",
                             json={"paragraphs": data.get("paragraphs", []),
                                   "source_language_hint": data.get("source_language_hint")})
    if name == "book_search":
        result = await gateway("GET", "/debug/books")
        query = str(data.get("query", "")).strip().casefold()
        folders = set(data.get("knowledge_folders") or [])
        books = [b for b in result.get("books", [])
                 if (not folders or b.get("folder") in folders)
                 and (not query or query in (str(b.get("title", "")) + " " + str(b.get("summary", ""))).casefold())]
        return {"books": books[:50], "count": len(books),
                "search_mode": "catalog_filter", "source": "/api/knowledge/debug/books"}
    if name == "knowledge_search":
        if not data.get("query"):
            raise HTTPException(422, "需要 query")
        params = {"q": data["query"]}
        if data.get("doc_ids"):
            params["doc_ids"] = ",".join(data["doc_ids"])
        if data.get("folder_path"):
            params["folder_path"] = data["folder_path"]
        return await gateway("GET", "/search", params=params)
    if name == "knowledge_locate":
        target = data.get("filename")
        if not target and data.get("doc_id"):
            result = await gateway("GET", "/debug/books")
            target = next((b.get("filename") for b in result.get("books", [])
                           if b.get("doc_id") == data["doc_id"]), None)
        if not target:
            raise HTTPException(404, "找不到 doc_id 对应的文件")
        params = {k: data[k] for k in ("page_no", "pdf_page_no", "paragraph_no") if data.get(k)}
        if not params:
            raise HTTPException(422, "需要页码或段落号；导航预览请先调用 book_search")
        return await gateway("GET", "/docs/" + filename(target) + "/paragraph-location", params=params)
    raise HTTPException(404, "未知原仓库工具")
