"""Read the five checked excerpts and translate old knowledge-library anchors."""

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote, urlencode

from pydantic import BaseModel, Field

ROOT = Path(__file__).with_name("data")


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


class Paragraph(BaseModel):
    paragraph_id: str
    paragraph_no: int = Field(ge=1)
    text: str = Field(min_length=1)
    bbox: dict | None = None


class SourcePage(BaseModel):
    source_id: str
    filename: str
    title: str
    asset_version: str
    pdf_page_no: int = Field(ge=1)
    printed_page: str | None = None
    page_meta: dict
    paragraphs: list[Paragraph]


class Corpus:
    def __init__(self, path: Path | None = None):
        if path is None:
            path = Path(os.environ.get("FISCAL_SOURCE_DIR", ROOT)) / "salt_corpus.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.origin = data["origin"].rstrip("/")
        collation_path = path.with_name("source_collations.json")
        self.collations = json.loads(collation_path.read_text(encoding="utf-8")) if collation_path.is_file() else {}
        self.pages = [SourcePage.model_validate(page) for page in data["pages"]]

    def evidence(self, stage: str, fetch_page: Callable[[str, int], dict] | None = None) -> dict[str, dict]:
        if stage not in {"initial", "baseline", "cross_document", "extension"}:
            raise ValueError("Unknown source stage")
        rows = {}
        for page in self.pages:
            linked = page.source_id == "jiangxi-salt-regulations"
            if (stage == "baseline" and linked) or (stage == "initial" and page.pdf_page_no == 36):
                continue
            if stage == "cross_document" and page.pdf_page_no != 12:
                continue
            if stage == "extension" and page.pdf_page_no != 36:
                continue
            paragraphs = page.paragraphs
            if fetch_page is not None:
                live = fetch_page(page.filename, page.pdf_page_no)
                current = {p.paragraph_id: p for p in map(Paragraph.model_validate, live["paragraphs"])}
                if live["filename"] != page.filename or live["pdf_page_no"] != page.pdf_page_no:
                    raise ValueError("Unexpected source page")
                if any(current.get(p.paragraph_id) != p for p in paragraphs) or live.get("page_meta") != page.page_meta:
                    raise ValueError(f"Source changed at {page.source_id} PDF {page.pdf_page_no}; review a new snapshot")
            document_url = f"{self.origin}/api/knowledge/docs/{quote(page.filename, safe='')}"
            for paragraph in paragraphs:
                key = f"{page.source_id}:{paragraph.paragraph_id}"
                query = urlencode({"pdf_page_no": page.pdf_page_no, "paragraph_no": paragraph.paragraph_no})
                entry = {
                    "anchor": key,
                    "source_doc_id": page.source_id,
                    "source_title": page.title,
                    "filename": page.filename,
                    "asset_version": page.asset_version,
                    "pdf_page_no": page.pdf_page_no,
                    "printed_page": page.printed_page,
                    "paragraph_id": paragraph.paragraph_id,
                    "paragraph_no": paragraph.paragraph_no,
                    "bbox": paragraph.bbox,
                    "page_meta": page.page_meta,
                    "excerpt": paragraph.text,
                    "excerpt_hash": digest(paragraph.text),
                    "locator_precision": "bbox" if paragraph.bbox else "paragraph",
                    "locator_url": f"{document_url}/paragraph-location?{query}",
                    "pdf_url": f"{document_url}#page={page.pdf_page_no}",
                    "page_image_url": f"{document_url}/page-image?pdf_page_no={page.pdf_page_no}",
                }
                entry.update(self.collations.get(key, {}))
                rows[key] = {"evidence_id": digest(entry), **entry}
        return rows


def read_project_page(filename: str, pdf_page_no: int) -> dict:
    """Use the existing project's local structured page reader for revalidation."""
    from src.community.knowledge_base.locator import locate_document
    from src.gateway.routers.knowledge import _build_structured_page_payload

    located = locate_document(thread_id=None, filename=filename)
    if not located or located.filename != filename:
        raise ValueError(f"Source file unavailable: {filename}")
    page = _build_structured_page_payload(located, page_no=None, pdf_page_no=pdf_page_no)
    if page is None:
        raise ValueError(f"Source PDF page unavailable: {pdf_page_no}")
    return page
