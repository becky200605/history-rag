"""Module-one OpenAPI and in-process knowledge route regression checks."""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "gateway"))
from module1.main import app as module_app  # noqa: E402
from module1.original import bind_gateway_app, gateway  # noqa: E402


class ModuleOneEmbeddedTests(unittest.TestCase):
    def setUp(self):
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

    def test_existing_knowledge_route_is_called_in_process(self):
        source = FastAPI()

        @source.get("/api/knowledge/debug/books")
        def books():
            return {"books": [{"doc_id": "source-1", "title": "财政史", "folder": "history"}]}

        bind_gateway_app(source)
        response = TestClient(module_app).post("/original/book-search", json={
            "query": "财政", "knowledge_folders": ["history"]})
        self.assertEqual(200, response.status_code)
        self.assertEqual("source-1", response.json()["books"][0]["doc_id"])

    def test_source_failure_is_not_fabricated_as_success(self):
        source = FastAPI()
        bind_gateway_app(source)
        with self.assertRaises(Exception):
            asyncio.run(gateway("GET", "/debug/books"))


if __name__ == "__main__":
    unittest.main()
