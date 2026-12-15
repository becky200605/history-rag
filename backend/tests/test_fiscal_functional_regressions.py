import importlib.util
from pathlib import Path
from types import SimpleNamespace

from src.community.fiscal_knowledge.models import FactBatch, Ontology
from src.community.fiscal_knowledge.pipeline import resolve_fact
from src.community.fiscal_knowledge.query import search_release


def test_explicit_period_and_region_filter_graph():
    data = Path(__file__).parents[1] / "src/community/fiscal_knowledge/data"
    ontology = Ontology.model_validate_json((data / "ontology_initial.json").read_text())
    facts = []
    for filename in ("facts_baseline.json", "facts_cross_document.json"):
        batch = FactBatch.model_validate_json((data / filename).read_text())
        for draft in batch.facts:
            fact = resolve_fact(draft, ontology)
            fact["evidence"] = [{"evidence_id": anchor, "source_doc_id": anchor.partition(":")[0],
                                 "filename": anchor, "pdf_page_no": 1, "paragraph_no": 1}
                                for anchor in draft.evidence]
            facts.append(fact)
    release = {"id": "fixture", "ontology": ontology.model_dump(), "facts": facts}
    match = search_release(release, "1942年食盐专卖谁主管", text_search=None)
    assert len(match["paths"][0]["edges"]) == 2
    for query in ("清代食盐专卖谁主管", "1942年山西食盐专卖谁主管", "清代山西食盐专卖谁主管"):
        result = search_release(release, query, text_search=None)
        assert result["status"] == "no_evidence"
        assert result["paths"] == []


def test_existing_agent_synchronizes_managed_tools(monkeypatch):
    script = Path(__file__).parents[2] / "scripts/nexent-local.py"
    spec = importlib.util.spec_from_file_location("nexent_local_functional", script)
    nexent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(nexent)
    tools = {name: i for i, name in enumerate(sorted(nexent.REQUIRED_TOOLS | {"get_history_asset"}), 1)}
    current = [{"tool_id": tool_id, "usage": nexent.MCP_NAME, "name": name}
               for name, tool_id in tools.items() if name != "get_history_asset"]
    current.append({"tool_id": 90, "usage": "external", "name": "existing"})
    discovered = [{"usage": nexent.MCP_NAME, "origin_name": name} for name in tools]
    sent = []

    def api(path, *, method="GET", data=None, key=None):
        if path == "/api/tool/scan_tool":
            return {}
        if path == "/api/tool/list":
            return [{"usage": nexent.MCP_NAME, "name": name, "tool_id": value} for name, value in tools.items()]
        if path == "/api/agent/search_info":
            return {"tools": current}
        assert path == "/api/agent/update"
        sent.append(data)
        current.append({"tool_id": tools["get_history_asset"], "usage": nexent.MCP_NAME, "name": "get_history_asset"})

    monkeypatch.setattr(nexent, "api", api)
    assert nexent.sync_agent_tools(7, discovered, "example")[0] == set(tools.values())
    nexent.sync_agent_tools(7, discovered, "example")
    assert sent == [{"agent_id": 7, "enabled_tool_ids": sorted([*tools.values(), 90])}]


def test_vector_failure_uses_only_shared_keyword_search(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.gateway import history_mcp

    def failed(*args, **kwargs):
        raise OSError("向量服务断开")

    def keyword(query, *, scopes):
        assert scopes == ["global"]
        return [
            {"filename": "史料.pdf", "source_type": "pdf", "page": 1, "content": "可引用的史料"},
            {"filename": "个人资料.pdf", "content": "私有", "metadata": {"scope": "user"}},
        ]

    monkeypatch.setenv("HISTORY_MCP_WEBSITE_ORIGIN", "https://history.example")
    monkeypatch.setattr(history_mcp, "get_retriever", lambda: SimpleNamespace(search_qdrant=failed, search=keyword))
    config = SimpleNamespace(enabled=True, qdrant=SimpleNamespace(mode="server", url="https://example.org"))
    monkeypatch.setattr(history_mcp, "get_knowledge_base_config", lambda: config)
    server = history_mcp.create_history_mcp()
    mcp = server.streamable_http_app()
    app = FastAPI(lifespan=lambda _: server.session_manager.run())
    app.mount("/internal", mcp)
    with TestClient(app) as client:
        result = client.post("/internal/history-mcp", headers={"Accept": "application/json, text/event-stream"}, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "search_history_evidence", "arguments": {"query": "史料"}},
        }).json()["result"]
        payload = result["structuredContent"]
    assert payload["search_mode"] == "keyword"
    assert payload["warning"]
    assert [item["text"] for item in payload["results"]] == ["可引用的史料"]
