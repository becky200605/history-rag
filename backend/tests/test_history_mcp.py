import json
from contextlib import closing
from importlib import import_module
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from fastapi.testclient import TestClient
from langchain_core.embeddings import DeterministicFakeEmbedding
from qdrant_client import QdrantClient, models

from src.community.knowledge_base import retriever
from src.config.knowledge_base_config import KnowledgeBaseConfig, QdrantConfig
from src.gateway import history_mcp

gateway_app = import_module("src.gateway.app")

MCP_PATH = "/internal/history-mcp"
HEADERS = {"Accept": "application/json, text/event-stream"}
QUERY = "民国财政史中，北洋政府的国库收入有哪些来源？"


@pytest.fixture
def create_gateway(monkeypatch):
    monkeypatch.setattr(gateway_app, "get_app_config", lambda: None)
    monkeypatch.setattr(gateway_app, "configure_persistent_error_logging", lambda: None)
    monkeypatch.setenv("HISTORY_MCP_WEBSITE_ORIGIN", "https://history.example")
    monkeypatch.delenv("HISTORY_ASSET_BASE_URL", raising=False)
    monkeypatch.delenv("HISTORY_GRAPH_BASE_URL", raising=False)
    return gateway_app.create_app


def _mcp(client, method, params=None):
    request = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        request["params"] = params
    response = client.post(MCP_PATH, json=request, headers=HEADERS)
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_mcp_searches_existing_collection_and_returns_original_citation(create_gateway, monkeypatch):
    config = KnowledgeBaseConfig(
        enabled=True,
        qdrant=QdrantConfig(mode="server", url="https://qdrant.example", collection_name="fiscal_history"),
    )
    monkeypatch.setattr(history_mcp, "get_knowledge_base_config", lambda: config)
    monkeypatch.setattr(retriever, "get_knowledge_base_config", lambda: config)
    embedding = DeterministicFakeEmbedding(size=8)
    monkeypatch.setattr(retriever, "get_embedding_model", lambda: embedding)
    filename = "财政史 #1%.pdf"
    metadata = {
        "filename": filename,
        "doc_id": "global:fiscal-history",
        "title": "财政史",
        "scope": "global",
        "source_type": "structured",
        "page_no": 3,
        "pdf_page_no": 6,
        "paragraph_no": 2,
    }
    excerpt = "北洋政府时期国库收入包括关税、盐税及各项直接税，并因年代和实际征收地区有所变化。"
    with closing(QdrantClient(":memory:")) as client:
        monkeypatch.setattr(retriever, "get_qdrant_client", lambda: client)
        monkeypatch.setattr(history_mcp, "get_retriever", retriever.KnowledgeBaseRetriever)
        client.create_collection(config.qdrant.collection_name, models.VectorParams(size=8, distance=models.Distance.COSINE))
        client.upsert(
            config.qdrant.collection_name,
            [
                models.PointStruct(
                    id=1,
                    vector=embedding.embed_query(QUERY),
                    payload={"page_content": excerpt, "metadata": metadata},
                ),
                *[
                    models.PointStruct(
                        id=point_id,
                        vector=embedding.embed_query(QUERY),
                        payload={
                            "page_content": excerpt,
                            "metadata": metadata | {"origin_scope": "thread"},
                        },
                    )
                    for point_id in range(2, 14)
                ],
            ],
        )

        with TestClient(create_gateway()) as gateway:
            initialized = _mcp(
                gateway,
                "initialize",
                {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
            )
            assert initialized["serverInfo"]["name"] == "history-rag"

            tools = _mcp(gateway, "tools/list")["tools"]
            assert {tool["name"] for tool in tools} == {"search_history_evidence", "calculate_fiscal_comparison", "verify_fiscal_table"}
            assert all(tool["annotations"]["readOnlyHint"] for tool in tools)

            args = {"name": "search_history_evidence", "arguments": {"query": QUERY, "limit": 1}}
            result = _mcp(gateway, "tools/call", args)
            assert result["isError"] is False
            assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
            [evidence] = result["structuredContent"]["results"]
            assert len(evidence["evidence_id"]) == 24
            assert _mcp(gateway, "tools/call", args)["structuredContent"]["results"] == [evidence]
            assert client.count(config.qdrant.collection_name).count == 13

    assert evidence["title"] == "财政史"
    assert evidence["text"] == excerpt
    original_url = urlsplit(evidence["original_url"])
    assert unquote(original_url.path) == f"/api/knowledge/docs/{filename}"
    assert original_url.fragment == "page=6"
    citation_url = urlsplit(evidence["url"])
    assert citation_url.path == "/workspace/knowledge/view"
    assert parse_qs(citation_url.query) == {
        "filename": [filename],
        "page_no": ["3"],
        "pdf_page_no": ["6"],
        "paragraph_no": ["2"],
        "original_url": [evidence["original_url"]],
    }


def test_mcp_mount_is_opt_in(create_gateway, monkeypatch):
    monkeypatch.delenv("HISTORY_MCP_WEBSITE_ORIGIN")
    with TestClient(create_gateway()) as gateway:
        assert gateway.get("/health").status_code == 200
        assert gateway.post(MCP_PATH).status_code == 404


def test_mcp_rejects_local_vector_config(create_gateway, monkeypatch):
    monkeypatch.setattr(history_mcp, "get_knowledge_base_config", lambda: KnowledgeBaseConfig(enabled=True))

    def unexpected_retriever():
        pytest.fail("未配置远程向量库时不应查询本地库")

    monkeypatch.setattr(history_mcp, "get_retriever", unexpected_retriever)
    with TestClient(create_gateway()) as gateway:
        result = _mcp(gateway, "tools/call", {"name": "search_history_evidence", "arguments": {"query": QUERY}})
        assert result["isError"] is True
        assert "远程向量库未配置" in result["content"][0]["text"]


def test_mcp_citation_supports_legacy_pdf_and_excludes_private_knowledge():
    result = {"filename": "财政史.pdf", "source_type": "pdf", "page": 0, "content": "财政史原文片段"}
    evidence = history_mcp._build_evidence(result, "https://history.example")
    assert evidence.pdf_page_no == 1
    assert evidence.url == evidence.original_url
    assert evidence.original_url.endswith("#page=1")

    assert history_mcp._build_evidence({**result, "metadata": {"scope": "user"}}, "https://history.example") is None
    assert history_mcp._build_evidence({**result, "metadata": {"origin_scope": "thread"}}, "https://history.example") is None

def test_mcp_uses_original_pdf_when_legacy_metadata_contains_a_parse_artifact():
    evidence = history_mcp._build_evidence(
        {
            "filename": "财政史.pdf",
            "source_type": "pdf",
            "page": 2,
            "content": "财政史原文片段",
            "metadata": {"structured_source_filename": "财政史.structured.json"},
        },
        "https://history.example",
    )
    assert evidence.original_url.endswith(".pdf#page=3")
