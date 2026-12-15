"""Module-one OpenAPI and in-process knowledge route regression checks."""
import asyncio
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "gateway"))
from module1.main import app as module_app  # noqa: E402
from module1.original import bind_gateway_app, gateway  # noqa: E402


class ModuleOneEmbeddedTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        credentials = patch.dict(os.environ, {"MODULE1_WRITE_TOKEN": "test-writer",
            "MODULE1_WRITER_ID": "verified-reviewer", "MODULE1_READ_TOKEN": "test-reader"})
        credentials.start()
        self.addCleanup(credentials.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.previous = os.environ.get("MODULE1_DB")
        os.environ["MODULE1_DB"] = str(Path(self.tmp.name) / "module1.sqlite3")

    def tearDown(self):
        bind_gateway_app(None)
        if self.previous is None:
            os.environ.pop("MODULE1_DB", None)
        else:
            os.environ["MODULE1_DB"] = self.previous
        self.tmp.cleanup()

    def test_contract_has_29_distinct_operations(self):
        spec = module_app.openapi()
        ids = [operation["operationId"] for methods in spec["paths"].values()
               for method, operation in methods.items() if method == "post"]
        self.assertEqual(29, len(ids))
        self.assertEqual(29, len(set(ids)))
        committed = json.loads((Path(__file__).resolve().parents[1] /
                                "src" / "gateway" / "module1" / "openapi.json").read_text(encoding="utf-8"))
        self.assertEqual(set(ids), {op["operationId"] for methods in committed["paths"].values()
                                    for op in methods.values() if "operationId" in op})
        self.assertEqual({"url": "/api/module1"}, committed["servers"][0])

    def test_mounted_url_routes_to_module_and_source(self):
        parent = FastAPI()

        @parent.get("/api/knowledge/debug/books")
        def books():
            return {"books": [{"doc_id": "d1", "filename": "A.pdf",
                               "title": "Fiscal History", "folder": "archives"}]}

        parent.mount("/api/module1", module_app)
        bind_gateway_app(parent)
        client = TestClient(parent)
        self.assertEqual(200, client.get("/api/module1/openapi.json").status_code)
        response = client.post("/api/module1/original/book-search", json={
            "query": "Fiscal", "knowledge_folders": ["archives"]})
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual("d1", response.json()["books"][0]["doc_id"])

    def test_existing_knowledge_route_is_called_in_process(self):
        source = FastAPI()

        @source.get("/api/knowledge/debug/books")
        def books():
            return {"books": [{"doc_id": "source-1", "title": "财政史", "folder": "history"}]}

        bind_gateway_app(source)
        response = TestClient(module_app, headers={"Authorization": "Bearer test-writer"}).post("/original/book-search", json={
            "query": "财政", "knowledge_folders": ["history"]})
        self.assertEqual(200, response.status_code)
        self.assertEqual("source-1", response.json()["books"][0]["doc_id"])

    def test_source_failure_is_not_fabricated_as_success(self):
        source = FastAPI()
        bind_gateway_app(source)
        with self.assertRaises(Exception):
            asyncio.run(gateway("GET", "/debug/books"))

    def test_new_assets_record_quality_and_versions(self):
        client = TestClient(module_app, headers={"Authorization": "Bearer test-writer"})
        source = {"document_id": "doc-1", "page": 3}
        created = client.post("/tables/structure", json={
            "document_id": "doc-1", "title": "收入", "source": source, "actor": "reviewer",
            "cells": [{"cell_id": "a", "row": 0, "column": 0, "raw": "120", "source": source}]}).json()
        table_id = created["asset_id"]
        self.assertEqual(1, len(client.post("/quality/issues", json={
            "document_id": "doc-1"}).json()["issues"]))
        self.assertEqual(200, client.post("/cells/semantics", json={
            "table_id": table_id, "cell_id": "a", "state": "value",
            "recognized": "120", "source": source, "actor": "reviewer"}).status_code)
        context = client.post("/tables/cell-context", json={
            "table_id": table_id, "cell_id": "a"}).json()
        self.assertEqual("120", context["cell"]["raw"])
        self.assertEqual(1, len(context["cell_semantics"]))
        self.assertEqual(200, client.post("/assets/version", json={
            "asset_id": table_id, "version": 1}).status_code)
        self.assertEqual(200, client.post("/assets/dual-value", json={
            "field": "year", "original": "民国二十五年", "normalized_candidate": "1936",
            "conversion_rule": "民国纪年加 1911", "confirmed": True,
            "source": source, "actor": "reviewer"}).status_code)

    def test_source_adapters_use_expected_routes_and_parameters(self):
        source = FastAPI()
        seen = []

        @source.api_route("/api/knowledge/{path:path}", methods=["GET", "POST", "PATCH", "DELETE"])
        async def capture(path: str, request: Request):
            body = await request.body()
            seen.append((request.method, "/" + path, dict(request.query_params), body))
            if path == "debug/books":
                return {"books": [{"doc_id": "d1", "filename": "A.pdf",
                                   "title": "财政史", "folder": "archives"}]}
            if path == "uploads/list":
                return {"files": [{"filename": "A.pdf", "folder": "archives"}], "count": 1}
            return {"success": True, "files": [{"filename": "A.pdf"}]}

        bind_gateway_app(source)
        client = TestClient(module_app, headers={"Authorization": "Bearer test-writer"})
        calls = [
            ("/original/get-ingestion-status", {"filename": "A.pdf"}, "GET", "/uploads/list"),
            ("/original/manage-document", {"filename": "A.pdf", "action": "reparse"}, "POST", "/uploads/A.pdf/reparse"),
            ("/original/extract-book-metadata", {"filename": "A.pdf"}, "POST", "/uploads/A.pdf/metadata/regenerate"),
            ("/original/review-book-metadata", {"filename": "A.pdf", "summary": "已核验"}, "PATCH", "/uploads/A.pdf/metadata"),
            ("/original/get-book-outline", {"filename": "A.pdf"}, "GET", "/docs/A.pdf/outline"),
            ("/original/get-structured-page", {"filename": "A.pdf", "pdf_page_no": 2}, "GET", "/docs/A.pdf/structured-page"),
            ("/original/translate-page", {"filename": "A.pdf", "paragraphs": [{"key": "p1", "text": "hello"}]}, "POST", "/docs/A.pdf/translate-blocks"),
            ("/original/knowledge-search", {"query": "税收", "doc_ids": ["d1"], "folder_path": ["archives"]}, "GET", "/search"),
            ("/original/knowledge-locate", {"doc_id": "d1", "page_no": 2}, "GET", "/docs/A.pdf/paragraph-location"),
        ]
        for url, payload, method, path in calls:
            with self.subTest(url=url):
                response = client.post(url, json=payload)
                self.assertEqual(200, response.status_code, response.text)
                self.assertEqual((method, path), seen[-1][:2])
        self.assertEqual("2", seen[5][2]["pdf_page_no"])
        self.assertEqual("d1", seen[7][2]["doc_ids"])
        self.assertEqual("archives", seen[7][2]["folder_path"])

    def test_upload_multipart_duplicate_and_invalid_input(self):
        source = FastAPI()
        bodies = []

        @source.post("/api/knowledge/uploads")
        async def upload(request: Request):
            bodies.append(await request.body())
            return {"success": True, "files": [{"filename": "A.txt"}], "message": "queued"}

        bind_gateway_app(source)
        client = TestClient(module_app, headers={"Authorization": "Bearer test-writer"})
        encoded = base64.b64encode(b"archive text").decode()
        first = client.post("/original/ingest-files", json={
            "files": [{"filename": "A.txt", "content_base64": encoded}]}).json()
        self.assertEqual("submitted", first["files"][0]["status"])
        self.assertIn(b"archive text", bodies[0])
        second = client.post("/original/ingest-files", json={
            "files": [{"filename": "B.txt", "content_base64": encoded}]}).json()
        self.assertEqual("duplicate_skipped", second["files"][0]["status"])
        self.assertEqual(1, len(bodies))
        rejected = client.post("/original/review-book-metadata", json={
            "filename": "A.txt", "publication_year": "1936"})
        self.assertEqual(422, rejected.status_code)

    def test_rejected_source_upload_is_not_recorded_as_duplicate(self):
        source = FastAPI()
        calls = []

        @source.post("/api/knowledge/uploads")
        def rejected():
            calls.append(1)
            return {"success": False, "files": [], "message": "rejected"}

        bind_gateway_app(source)
        client = TestClient(module_app, headers={"Authorization": "Bearer test-writer"})
        payload = {"files": [{"filename": "A.txt", "content_base64": base64.b64encode(b"same").decode()}]}
        self.assertEqual("failed", client.post("/original/ingest-files", json=payload).json()["files"][0]["status"])
        self.assertEqual("failed", client.post("/original/ingest-files", json=payload).json()["files"][0]["status"])
        self.assertEqual(2, len(calls))

    def test_folder_preview_checks_current_state_before_commit(self):
        source = FastAPI()
        changes = []

        @source.get("/api/knowledge/uploads/list")
        def listing():
            return {"files": [{"filename": "A.pdf", "folder": "old"}]}

        @source.patch("/api/knowledge/uploads/A.pdf/metadata")
        async def update(request: Request):
            changes.append(await request.json())
            return {"success": True}

        bind_gateway_app(source)
        client = TestClient(module_app, headers={"Authorization": "Bearer test-writer"})
        preview = client.post("/folders/preview", json={"actor": "reviewer", "moves": [
            {"filename": "A.pdf", "from_folder": "old", "to_folder": "new"}]}).json()
        committed = client.post("/folders/commit", json={
            "asset_id": preview["asset_id"], "version": 1})
        self.assertEqual(200, committed.status_code, committed.text)
        self.assertEqual([{"folder": "new"}], changes)
        self.assertEqual(409, client.post("/folders/commit", json={
            "asset_id": preview["asset_id"], "version": 1}).status_code)

    def test_reconciliation_does_not_change_printed_value(self):
        client = TestClient(module_app, headers={"Authorization": "Bearer test-writer"})
        source = {"document_id": "doc-1", "page": 5}
        response = client.post("/tables/reconcile", json={
            "terms": [{"name": "a", "value": "120", "source": source},
                      {"name": "b", "value": "80", "source": source},
                      {"name": "c", "value": "50", "source": source}],
            "reported_total": {"name": "total", "value": "2500", "source": source},
            "unit": "yuan", "included_terms_confirmed": True})
        self.assertEqual(200, response.status_code)
        self.assertEqual("250", response.json()["calculated_total"])
        self.assertEqual("2500", response.json()["reported_total"])
        self.assertEqual("difference_pending_review", response.json()["status"])
        self.assertEqual("unverifiable", client.post("/tables/reconcile", json={
            "terms": [{"name": "a", "value": "120", "source": source}],
            "reported_total": {"name": "total", "value": "120", "source": source},
            "unit": "yuan"}).json()["status"])

    def test_asset_revision_keeps_old_reference_and_rejects_stale_write(self):
        client = TestClient(module_app, headers={"Authorization": "Bearer test-writer"})
        source = {"document_id": "doc-1", "page": 12}
        first = client.post("/tables/structure", json={
            "document_id": "doc-1", "title": "Revenue", "source": source,
            "actor": "reviewer", "cells": [{"cell_id": "c1", "row": 0,
                "column": 0, "raw": "1250", "source": source}]}).json()
        asset_id = first["asset_id"]
        revision = {"asset_id": asset_id, "expected_version": 1, "actor": "reviewer",
                    "reason": "checked scan", "payload": {"source": source, "verification": "verified"}}
        self.assertEqual(200, client.post("/assets/revise", json=revision).status_code)
        old = client.post("/assets/version", json={"asset_id": asset_id, "version": 1}).json()
        self.assertTrue(old["superseded"])
        self.assertNotIn("verification", old["payload"])
        self.assertEqual(409, client.post("/assets/revise", json=revision).status_code)


if __name__ == "__main__":
    unittest.main()



def test_write_requires_service_credentials_and_uses_server_actor(monkeypatch, tmp_path):
    monkeypatch.setenv("MODULE1_DB", str(tmp_path / "assets.sqlite"))
    monkeypatch.setenv("MODULE1_WRITE_TOKEN", "test-writer")
    monkeypatch.setenv("MODULE1_WRITER_ID", "verified-reviewer")
    monkeypatch.setenv("MODULE1_READ_TOKEN", "test-reader")
    client = TestClient(module_app)
    page = {"document_id": "demo", "page": 2, "url": "https://example.org/source.pdf#page=2"}
    table = {"document_id": "demo", "title": "合计", "actor": "client-name", "source": page,
             "cells": [{"cell_id": "x", "row": 1, "column": 1, "source": page, "raw": "100", "verification": "verified"}]}
    assert client.post("/tables/structure", json=table).status_code == 401
    created = client.post("/tables/structure", json=table, headers={"Authorization": "Bearer test-writer"})
    assert created.status_code == 200
    assert created.json()["actor"] == "verified-reviewer"
    key = created.json()["asset_id"]
    route = f"/api/assets/{key}?version=1"
    assert client.get(route, headers={"Authorization": "Bearer test-writer"}).status_code == 403
    result = client.get(route, headers={"Authorization": "Bearer test-reader"})
    assert result.status_code == 200
    assert result.json()["cells"][0]["value"] == "100"
    assert result.json()["version"] == 1


def test_reconcile_rejects_duplicate_cell():
    client = TestClient(module_app)
    location = {"document_id": "demo", "page": 2}
    terms = [{"name": name, "value": "100", "source": location, "cell_id": "same-cell"} for name in ("甲", "乙")]
    response = client.post("/tables/reconcile", json={
        "terms": terms, "reported_total": {"name": "合计", "value": "200", "source": location},
        "unit": "元", "included_terms_confirmed": True,
    })
    assert response.status_code == 200
    assert response.json()["status"] == "unverifiable"
