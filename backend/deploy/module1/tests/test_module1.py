import os
import base64
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from main import app  # noqa: E402


class ModuleOneTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        credentials = patch.dict(os.environ, {"MODULE1_WRITE_TOKEN": "test-writer",
            "MODULE1_WRITER_ID": "verified-reviewer", "MODULE1_READ_TOKEN": "test-reader"})
        credentials.start()
        self.addCleanup(credentials.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = os.environ.get("MODULE1_DB")
        os.environ["MODULE1_DB"] = str(Path(self.tmp.name) / "data.sqlite3")
        os.environ["MODULE1_DATA_DIR"] = str(Path(self.tmp.name) / "files")
        self.client = TestClient(app, headers={"Authorization": "Bearer test-writer"})

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("MODULE1_DB", None)
        else:
            os.environ["MODULE1_DB"] = self.old_db
        self.tmp.cleanup()

    def test_all_29_operations_have_distinct_ids(self):
        operations = [operation["operationId"]
                      for methods in self.client.get("/openapi.json").json()["paths"].values()
                      for method, operation in methods.items() if method in {"get", "post"}]
        self.assertEqual(29, len(operations))
        self.assertEqual(29, len(set(operations)))

    def test_table_context_issue_and_version_history(self):
        source = {"document_id": "archive-1", "page": 36}
        created = self.client.post("/tables/structure", json={
            "document_id": "archive-1", "title": "田赋收入", "source": source,
            "actor": "reviewer", "cells": [{"cell_id": "row1col1", "row": 0,
              "column": 0, "raw": "1,250", "source": source}]}).json()
        table_id = created["asset_id"]
        issues = self.client.post("/quality/issues", json={"document_id": "archive-1"}).json()["issues"]
        self.assertEqual(1, len(issues))
        self.assertEqual("restricted", issues[0]["payload"]["availability"])
        self.assertEqual(200, self.client.post("/cells/semantics", json={
            "table_id": table_id, "cell_id": "row1col1", "state": "value",
            "recognized": "1250", "source": source, "actor": "reviewer"}).status_code)
        context = self.client.post("/tables/cell-context", json={
            "table_id": table_id, "cell_id": "row1col1"}).json()
        self.assertEqual("1,250", context["cell"]["raw"])
        self.assertEqual(1, len(context["cell_semantics"]))
        corrected = self.client.post("/assets/revise", json={
            "asset_id": table_id, "expected_version": 1, "actor": "reviewer",
            "reason": "对照原扫描件", "payload": {"source": source, "verification": "verified"}})
        self.assertEqual(200, corrected.status_code)
        old = self.client.post("/assets/version", json={"asset_id": table_id, "version": 1}).json()
        self.assertTrue(old["superseded"])
        self.assertNotIn("verification", old["payload"])
        self.assertEqual(409, self.client.post("/assets/revise", json={
            "asset_id": table_id, "expected_version": 1, "actor": "reviewer",
            "reason": "过期更新", "payload": {"source": source}}).status_code)

    def test_reconcile_never_changes_printed_total(self):
        source = {"document_id": "archive-1", "page": 2}
        result = self.client.post("/tables/reconcile", json={
            "terms": [{"name": "a", "value": "120", "source": source},
                      {"name": "b", "value": "80", "source": source},
                      {"name": "c", "value": "50", "source": source}],
            "reported_total": {"name": "total", "value": "2500", "source": source},
            "unit": "元", "included_terms_confirmed": True}).json()
        self.assertEqual("250", result["calculated_total"])
        self.assertEqual("2500", result["reported_total"])
        self.assertEqual("difference_pending_review", result["status"])

    def test_standalone_pipeline(self):
        encoded = base64.b64encode('财政收入 1250 元'.encode()).decode()
        first = self.client.post('/original/ingest-files', json={'files': [
            {'filename': 'fiscal.txt', 'content_base64': encoded}], 'folder_path': 'history'}).json()
        self.assertEqual('completed', first['files'][0]['status'])
        doc_id = first['files'][0]['doc_id']
        second = self.client.post('/original/ingest-files', json={'files': [
            {'filename': 'copy.txt', 'content_base64': encoded}]}).json()
        self.assertEqual('duplicate_skipped', second['files'][0]['status'])
        books = self.client.post('/original/book-search', json={
            'query': 'fiscal', 'knowledge_folders': ['history']}).json()
        self.assertEqual(doc_id, books['books'][0]['doc_id'])
        hits = self.client.post('/original/knowledge-search', json={'query': '财政收入'}).json()
        self.assertEqual(doc_id, hits['results'][0]['doc_id'])
        location = self.client.post('/original/knowledge-locate', json={
            'doc_id': doc_id, 'page_no': 1, 'paragraph_no': 1}).json()
        self.assertIn('1250', location['paragraphs'][0]['text'])

    def test_pdf_blocks(self):
        import fitz
        pdf = fitz.open()
        page = pdf.new_page()
        page.insert_text((40, 40), 'Fiscal revenue 250')
        encoded = base64.b64encode(pdf.tobytes()).decode()
        pdf.close()
        result = self.client.post('/original/ingest-files', json={'files': [
            {'filename': 'book.pdf', 'content_base64': encoded}]}).json()
        self.assertEqual('completed', result['files'][0]['status'])
        parsed = self.client.post('/original/get-structured-page', json={
            'filename': 'book.pdf', 'page_no': 1}).json()
        self.assertIn('Fiscal revenue', parsed['text'])
        self.assertEqual(4, len(parsed['blocks'][0]['bbox']))
    def test_folder_reorganization_checks_source_and_commits_each_file(self):
        preview = self.client.post("/folders/preview", json={"actor": "reviewer", "moves": [
            {"filename": "a.pdf", "from_folder": "旧", "to_folder": "新"}]}).json()
        calls = []

        async def fake_gateway(method, path, **kwargs):
            calls.append((method, path, kwargs))
            if method == "GET":
                return {"files": [{"filename": "a.pdf", "folder": "旧"}]}
            return {"success": True}

        with patch("main.gateway", side_effect=fake_gateway):
            applied = self.client.post("/folders/commit", json={
                "asset_id": preview["asset_id"], "version": 1})
        self.assertEqual(200, applied.status_code)
        self.assertEqual("applied", applied.json()["payload"]["state"])
        self.assertEqual("/uploads/a.pdf/metadata", calls[1][1])
        self.assertEqual({"folder": "新"}, calls[1][2]["json"])

    def test_recorded_symbol_requires_explanation_source(self):
        table = self.client.post("/tables/structure", json={
            "document_id": "d", "title": "表", "source": {"document_id": "d", "page": 1},
            "actor": "a", "cells": [{"cell_id": "c", "row": 0, "column": 0,
              "source": {"document_id": "d", "page": 1}}]}).json()
        result = self.client.post("/cells/semantics", json={
            "table_id": table["asset_id"], "cell_id": "c", "state": "dash",
            "original_symbol": "—", "meaning": "无发生额",
            "source": {"document_id": "d", "page": 1}, "actor": "a"})
        self.assertEqual(422, result.status_code)

    def test_html_table_preserves_merged_header(self):
        source = {"document_id": "d", "page": 4}
        result = self.client.post("/tables/structure", json={
            "document_id": "d", "title": "税收", "source": source, "actor": "a",
            "raw_table": "<table><tr><th rowspan='2'>地区</th><th colspan='2'>收入</th></tr>"
                         "<tr><th>田赋</th><th>盐税</th></tr>"
                         "<tr><td>甲省</td><td>120</td><td>80</td></tr></table>"})
        self.assertEqual(200, result.status_code)
        cells = result.json()["payload"]["cells"]
        self.assertEqual((0, 1, 2), (cells[1]["row"], cells[1]["column"], cells[1]["colspan"]))
        number = next(c for c in cells if c["raw"] == "120")
        self.assertEqual(1, number["column"])
        self.assertIn("收入", number["column_header"])


if __name__ == "__main__":
    unittest.main()
