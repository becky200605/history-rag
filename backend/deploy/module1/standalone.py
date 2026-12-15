"""Local implementation of the eleven source capabilities; no Gateway required."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import uuid
from pathlib import Path
from urllib.parse import unquote

from fastapi import HTTPException
from archive_db import archive_query
from vector_archive import vector_search
from store import connection, now


def filename(value):
    name = str(value or "")
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        raise HTTPException(422, "Invalid filename")
    return name


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS documents (
      id TEXT PRIMARY KEY, filename TEXT NOT NULL, digest TEXT NOT NULL,
      folder TEXT NOT NULL, status TEXT NOT NULL, error TEXT,
      metadata TEXT NOT NULL, path TEXT NOT NULL, created TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS documents_digest ON documents(digest);
    CREATE TABLE IF NOT EXISTS pages (
      doc_id TEXT NOT NULL, page_no INTEGER NOT NULL, text TEXT NOT NULL,
      blocks TEXT NOT NULL, PRIMARY KEY(doc_id,page_no)
    );
    """)


def root():
    path = Path(os.getenv("MODULE1_DATA_DIR", str(Path(__file__).with_name("data"))))
    path.mkdir(parents=True, exist_ok=True)
    return path


def select(db, name=None, doc_id=None):
    setup(db)
    if name:
        row = db.execute("SELECT * FROM documents WHERE filename=? ORDER BY created DESC LIMIT 1", (filename(name),)).fetchone()
    else:
        row = db.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    result = dict(row)
    result["metadata"] = json.loads(result["metadata"])
    return result


def parse(path):
    ext = path.suffix.lower()
    pages, meta = [], {}
    if ext == ".pdf":
        import fitz
        with fitz.open(path) as pdf:
            meta = {"title": pdf.metadata.get("title") or path.stem,
                    "author": pdf.metadata.get("author") or "",
                    "outline": [{"level": a, "title": b, "page_no": c} for a, b, c in pdf.get_toc()]}
            for i, page in enumerate(pdf, 1):
                blocks = [{"paragraph_no": j, "text": b[4].strip(), "bbox": list(b[:4]),
                           "page_no": i, "pdf_page_no": i, "book_page_no": None}
                          for j, b in enumerate((b for b in page.get_text("blocks") if b[4].strip()), 1)]
                pages.append((i, "\n".join(b["text"] for b in blocks), blocks))
    elif ext in {".txt", ".md", ".csv"}:
        text = path.read_text(encoding="utf-8-sig")
        for i, start in enumerate(range(0, max(1, len(text)), 6000), 1):
            chunk = text[start:start+6000]
            blocks = [{"paragraph_no": j, "text": t, "bbox": None,
                       "page_no": i, "pdf_page_no": None, "book_page_no": None}
                      for j, t in enumerate(filter(None, re.split(r"\n\s*\n", chunk)), 1)]
            pages.append((i, chunk, blocks))
    elif ext in {".xlsx", ".xlsm"}:
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            for i, sheet in enumerate(wb.worksheets, 1):
                text = "\n".join("\t".join("" if v is None else str(v) for v in row)
                                 for row in sheet.iter_rows(values_only=True))
                pages.append((i, text, [{"paragraph_no": 1, "text": text,
                    "bbox": None, "page_no": i, "pdf_page_no": None, "book_page_no": None}]))
        finally:
            wb.close()
    elif ext in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"}:
        pages.append((1, "", []))
    else:
        raise ValueError("Unsupported format: PDF, TXT, MD, CSV, XLSX or image required")
    if not any(text.strip() for _, text, _ in pages):
        meta["ocr_required"] = True
    return pages, meta


def reparse(db, doc):
    try:
        pages, inferred = parse(Path(doc["path"]))
        metadata = {**inferred, **doc["metadata"]}
        metadata.setdefault("title", Path(doc["filename"]).stem)
        db.execute("DELETE FROM pages WHERE doc_id=?", (doc["id"],))
        db.executemany("INSERT INTO pages VALUES (?,?,?,?)",
                       [(doc["id"], n, text, json.dumps(blocks, ensure_ascii=False)) for n, text, blocks in pages])
        status = "needs_ocr" if metadata.get("ocr_required") else "completed"
        db.execute("UPDATE documents SET status=?,error=NULL,metadata=? WHERE id=?",
                   (status, json.dumps(metadata, ensure_ascii=False), doc["id"]))
        return {"doc_id": doc["id"], "filename": doc["filename"], "status": status,
                "page_count": len(pages), "ocr_required": bool(metadata.get("ocr_required"))}
    except Exception as exc:
        db.execute("UPDATE documents SET status='failed',error=? WHERE id=?", (str(exc)[:500], doc["id"]))
        return {"doc_id": doc["id"], "filename": doc["filename"], "status": "failed", "error": str(exc)[:500]}


def page_image(doc_id: str, page_no: int):
    if page_no < 1:
        raise HTTPException(422, "Invalid page number")
    with connection() as db:
        doc = select(db, doc_id=doc_id)
    path = Path(doc["path"])
    if path.suffix.lower() == ".pdf":
        import fitz
        with fitz.open(path) as pdf:
            if page_no > len(pdf):
                raise HTTPException(404, "Page not found")
            return pdf[page_no-1].get_pixmap(matrix=fitz.Matrix(1.5, 1.5)).tobytes("png"), "image/png"
    if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"} and page_no == 1:
        from PIL import Image
        import io
        image = Image.open(path)
        output = io.BytesIO()
        image.save(output, format="PNG")
        return output.getvalue(), "image/png"
    raise HTTPException(404, "Page image unavailable")


async def gateway(method, path, *, params=None, json=None, files=None, data=None):
    """Compatibility for folder commit; only accesses the local SQLite database."""
    with connection() as db:
        setup(db)
        if method == "GET" and path == "/uploads/list":
            rows = [{"filename": r["filename"], "folder": r["folder"], "doc_id": r["id"]}
                    for r in db.execute("SELECT * FROM documents")]
            return {"files": rows, "count": len(rows)}
        if method == "PATCH" and path.startswith("/uploads/") and path.endswith("/metadata"):
            doc = select(db, name=unquote(path[len("/uploads/"):-len("/metadata")]))
            values = {**doc["metadata"], **(json or {})}
            folder = values.get("folder") or ""
            db.execute("UPDATE documents SET metadata=?,folder=? WHERE id=?",
                       (globals()["json"].dumps(values, ensure_ascii=False), folder, doc["id"]))
            return {"doc_id": doc["id"], "folder": folder, "metadata": values}
    raise HTTPException(404, "Unknown local route")


async def dispatch(name, data):
    with connection() as db:
        setup(db)
        if name in {"knowledge_locate", "get_structured_page"}:
            key = "id" if data.get("doc_id") else "filename"
            value = data.get("doc_id") or data.get("filename")
            if value and not db.execute(
                f"SELECT 1 FROM documents WHERE {key}=?", (value,)
            ).fetchone():
                remote = archive_query(name, data)
                if remote is not None:
                    return remote
        if name == "ingest_files":
            results = []
            for item in data.get("files") or []:
                try:
                    clean = filename(item.get("filename"))
                    content = base64.b64decode(item["content_base64"], validate=True)
                    if len(content) > 32 * 1024 * 1024:
                        raise ValueError("File exceeds 32 MiB")
                    digest = hashlib.sha256(content).hexdigest()
                    duplicate = db.execute("SELECT * FROM documents WHERE digest=? LIMIT 1", (digest,)).fetchone()
                    if duplicate and data.get("on_duplicate", "skip") == "skip":
                        results.append({"filename": clean, "sha256": digest, "status": "duplicate_skipped",
                                        "existing_filename": duplicate["filename"], "doc_id": duplicate["id"]})
                        continue
                    doc_id = str(uuid.uuid4())
                    path = root() / (doc_id + Path(clean).suffix.lower())
                    path.write_bytes(content)
                    metadata = {"title": Path(clean).stem, "document_type": data.get("document_type_hint")}
                    db.execute("INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?)", (doc_id, clean, digest,
                        data.get("folder_path") or "", "queued", None,
                        json.dumps(metadata, ensure_ascii=False), str(path), now()))
                    results.append({**reparse(db, {"id": doc_id, "filename": clean,
                        "path": str(path), "metadata": metadata}), "sha256": digest})
                except Exception as exc:
                    results.append({"filename": item.get("filename", ""), "status": "failed", "error": str(exc)[:500]})
            return {"files": results}
        if name == "get_ingestion_status":
            rows = db.execute("SELECT id,filename,folder,status,error,metadata FROM documents" +
                              (" WHERE filename=?" if data.get("filename") else ""),
                              (data["filename"],) if data.get("filename") else ()).fetchall()
            return {"files": [{**dict(r), "doc_id": r["id"], "metadata": json.loads(r["metadata"])} for r in rows],
                    "count": len(rows)}
        if name in {"manage_document", "extract_book_metadata", "review_book_metadata",
                    "get_book_outline", "get_structured_page", "translate_page"}:
            doc = select(db, name=data.get("filename"))
            if name == "manage_document":
                action = data.get("action")
                if action == "delete":
                    db.execute("DELETE FROM pages WHERE doc_id=?", (doc["id"],))
                    db.execute("DELETE FROM documents WHERE id=?", (doc["id"],))
                    Path(doc["path"]).unlink(missing_ok=True)
                    return {"doc_id": doc["id"], "status": "deleted"}
                if action == "reparse":
                    return reparse(db, doc)
                if action in {"reindex", "build-index"}:
                    return {"doc_id": doc["id"], "status": "indexed", "method": "local_lexical"}
                raise HTTPException(422, "Unknown action")
            if name == "extract_book_metadata":
                text = " ".join(r[0] for r in db.execute("SELECT text FROM pages WHERE doc_id=? ORDER BY page_no LIMIT 3", (doc["id"],)))
                metadata = dict(doc["metadata"])
                years = re.findall(r"(?:18|19|20)\d{2}", text[:3000])
                if years and not metadata.get("publication_year"):
                    metadata["publication_year_candidate"] = {"value": years[0], "confidence": 0.3,
                        "evidence": {"page_no": 1, "excerpt": text[:150]}}
                return {"doc_id": doc["id"], "metadata": metadata, "status": "draft_requires_review"}
            if name == "review_book_metadata":
                metadata = {**doc["metadata"], **{k: v for k, v in data.items() if k != "filename"}}
                db.execute("UPDATE documents SET metadata=?,folder=? WHERE id=?",
                           (json.dumps(metadata, ensure_ascii=False), metadata.get("folder") or doc["folder"], doc["id"]))
                return {"doc_id": doc["id"], "metadata": metadata}
            if name == "get_book_outline":
                return {"doc_id": doc["id"], "outline": doc["metadata"].get("outline", [])}
            if name == "translate_page":
                raise HTTPException(501, "Translation model not configured")
            number = data.get("page_no") or data.get("pdf_page_no")
            if not number:
                raise HTTPException(422, "Page number required")
            page = db.execute("SELECT * FROM pages WHERE doc_id=? AND page_no=?", (doc["id"], number)).fetchone()
            if not page:
                raise HTTPException(404, "Page not found")
            return {"doc_id": doc["id"], "filename": doc["filename"], "page_no": number,
                    "pdf_page_no": number if Path(doc["filename"]).suffix.lower() == ".pdf" else None,
                    "book_page_no": None, "text": page["text"], "blocks": json.loads(page["blocks"]),
                    "ocr_required": bool(doc["metadata"].get("ocr_required"))}
        if name == "book_search":
            query = str(data.get("query") or "").casefold()
            folders = set(data.get("knowledge_folders") or [])
            books = [{"doc_id": r["id"], "filename": r["filename"], "title": r["metadata"].get("title"),
                      "summary": r["metadata"].get("summary"), "folder": r["folder"], "status": r["status"]}
                     for r in (select(db, doc_id=x[0]) for x in db.execute("SELECT id FROM documents"))
                     if (not folders or r["folder"] in folders) and
                     (not query or query in (str(r["metadata"].get("title")) + " " + str(r["metadata"].get("summary"))).casefold())]
            remote = archive_query(name, data) or []
            return {"books": (books + remote)[:50], "count": len(books) + len(remote),
                    "search_mode": "local_and_archive_catalog" if remote else "local_catalog"}
        if name == "knowledge_search":
            query = str(data.get("query") or "").strip()
            if not query:
                raise HTTPException(422, "Query required")
            terms = [x.casefold() for x in re.findall(r"[\u4e00-\u9fff]|[A-Za-z0-9]+", query)]
            ids, folders = set(data.get("doc_ids") or []), set(data.get("folder_path") or [])
            hits = []
            for row in db.execute("SELECT p.doc_id,p.page_no,p.text,d.filename,d.folder FROM pages p JOIN documents d ON d.id=p.doc_id"):
                if (ids and row["doc_id"] not in ids) or (folders and row["folder"] not in folders):
                    continue
                text = row["text"].casefold()
                score = sum(text.count(t) for t in terms)
                if score:
                    offset = min(text.find(t) for t in terms if t in text)
                    hits.append({"doc_id": row["doc_id"], "filename": row["filename"],
                        "page_no": row["page_no"], "pdf_page_no": row["page_no"], "score": score,
                        "excerpt": row["text"][max(0,offset-60):offset+180]})
            hits.sort(key=lambda h: -h["score"])
            warning = None
            try:
                vector = await vector_search(data)
            except HTTPException as exc:
                if exc.status_code not in {502, 503}:
                    raise
                vector = None
                warning = "向量检索不可用，已使用关键词检索。"
            remote = archive_query(name, data) or [] if vector is None else vector
            return {"results": (remote + hits)[:50], "count": len(hits) + len(remote),
                    "search_mode": "local_and_qdrant" if vector is not None else (
                        "local_and_archive_lexical" if remote else "local_lexical"),
                    "warning": warning}
        if name == "knowledge_locate":
            doc = select(db, name=data.get("filename"), doc_id=data.get("doc_id"))
            number = data.get("page_no") or data.get("pdf_page_no")
            if not number:
                raise HTTPException(422, "Page required")
            page = db.execute("SELECT * FROM pages WHERE doc_id=? AND page_no=?", (doc["id"], number)).fetchone()
            if not page:
                raise HTTPException(404, "Page not found")
            blocks = json.loads(page["blocks"])
            if data.get("paragraph_no"):
                blocks = [b for b in blocks if b["paragraph_no"] == data["paragraph_no"]]
                if not blocks:
                    raise HTTPException(404, "Paragraph not found")
            return {"doc_id": doc["id"], "filename": doc["filename"], "page_no": number,
                    "pdf_page_no": number, "paragraphs": blocks}
    raise HTTPException(404, "Unknown tool")
