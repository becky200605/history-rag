"""Read the history-rag paragraph database without modifying it."""
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from fastapi import HTTPException


@contextmanager
def archive_db():
    configured = os.getenv("MODULE1_ARCHIVE_DB")
    path = Path(configured) if configured else (
        Path(__file__).resolve().parents[3] / "knowledge" / "paragraphs.db"
    )
    if not path.is_file():
        if configured:
            raise HTTPException(503, "Configured archive database was not found")
        yield None
        return
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            yield db
    except sqlite3.Error as exc:
        raise HTTPException(503, "Cannot read the history-rag paragraph database") from exc


def archive_query(operation, data):
    with archive_db() as db:
        if db is None:
            return None
        if operation == "book_search":
            if data.get("knowledge_folders"):
                return []
            query = data["query"].strip()
            return [dict(row, data_source="archive_db") for row in db.execute(
                "SELECT doc_id, filename, title, source_url FROM books "
                "WHERE instr(lower(title), lower(?)) OR instr(lower(filename), lower(?)) "
                "ORDER BY title, doc_id LIMIT 50", (query, query)
            )]
        if operation == "knowledge_search":
            if data.get("folder_path") or not data["query"].strip():
                return []
            ids = data.get("doc_ids") or []
            scope = " AND p.doc_id IN (" + ",".join("?" for _ in ids) + ")" if ids else ""
            return [dict(row, data_source="archive_db") for row in db.execute(
                "SELECT p.doc_id, b.filename, p.page_no, p.pdf_page_no, p.book_page_no, "
                "p.paragraph_no, p.paragraph_id, substr(p.text, max(1,instr(lower(p.text), lower(?))-60), 300) AS excerpt, "
                "b.source_url FROM paragraphs p JOIN books b ON p.doc_id=b.doc_id "
                "WHERE instr(lower(p.text), lower(?))" + scope +
                " ORDER BY p.doc_id, p.pdf_page_no, p.paragraph_no LIMIT 50",
                (data["query"].strip(), data["query"].strip(), *ids)
            )]

        doc_id, filename = data.get("doc_id"), data.get("filename")
        if doc_id:
            books = db.execute("SELECT * FROM books WHERE doc_id=?", (doc_id,)).fetchall()
        elif filename:
            books = db.execute("SELECT * FROM books WHERE filename=? ORDER BY doc_id LIMIT 2", (filename,)).fetchall()
        else:
            return None
        if not books:
            return None
        if len(books) > 1:
            raise HTTPException(409, "Multiple archive documents share that filename; supply doc_id")
        book = books[0]
        pdf_page, page = data.get("pdf_page_no"), data.get("page_no")
        if not (pdf_page or page):
            raise HTTPException(422, "Page number required")
        column = "pdf_page_no" if pdf_page else "page_no"
        rows = db.execute(
            f"SELECT * FROM paragraphs WHERE doc_id=? AND {column}=? "
            "ORDER BY pdf_page_no, paragraph_no", (book["doc_id"], pdf_page or page)
        ).fetchall()
        if data.get("paragraph_no"):
            rows = [row for row in rows if row["paragraph_no"] == data["paragraph_no"]]
        if not rows:
            raise HTTPException(404, "Archive page or paragraph not found")
        blocks = []
        for row in rows:
            block = {key: row[key] for key in ("paragraph_id", "paragraph_no", "text")}
            if "position" in row.keys() and row["position"]:
                block["position"] = json.loads(row["position"])
            blocks.append(block)
        return {
            "doc_id": book["doc_id"], "filename": book["filename"], "source_url": book["source_url"],
            "page_no": rows[0]["page_no"], "pdf_page_no": rows[0]["pdf_page_no"],
            "book_page_no": rows[0]["book_page_no"], "paragraphs": blocks, "blocks": blocks,
            "text": "\n\n".join(block["text"] for block in blocks), "data_source": "archive_db",
        }
