import json
from importlib import import_module

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.community.fiscal_knowledge import evidence_api as fiscal_evidence
from src.community.fiscal_knowledge import review_api as fiscal_knowledge
from src.community.fiscal_knowledge.models import Annotation, Ontology, PublishRequest
from src.community.fiscal_knowledge.pipeline import build_candidates
from src.community.fiscal_knowledge.sources import ROOT, Corpus
from src.community.fiscal_knowledge.storage import Store


def reviewed_corpus():
    try:
        return Corpus()
    except FileNotFoundError:
        pytest.skip("Provide the team-authorized fiscal source fixtures via FISCAL_SOURCE_DIR.")

def apply_batch(store, kind, stage):
    base_id = store.current()
    base = Ontology.model_validate(store.release(base_id)["ontology"]) if base_id else None
    raw = json.loads((ROOT / f"{kind}_{stage}.json").read_text(encoding="utf-8"))
    ids = store.queue(base_id, list(build_candidates(kind, raw, reviewed_corpus().evidence(stage), base)), {"mode": "fixture"})
    for cid in ids:
        store.decide(cid, Annotation(status="approved", reason="test"), "tester")
    return store.publish(PublishRequest(base_release_id=base_id, candidate_ids=ids), "tester")


def test_cross_document_fallback_tools_and_versioned_permissions(tmp_path, monkeypatch):
    database = Store(tmp_path / "fiscal.sqlite")
    monkeypatch.setenv("FISCAL_DB_PATH", str(database.path))
    monkeypatch.setenv("FISCAL_READ_TOKEN", "read-only")
    monkeypatch.setenv("FISCAL_REVIEW_TOKEN", "review-only")
    monkeypatch.setenv("FISCAL_REVIEWER_ID", "test-reviewer")
    monkeypatch.setattr(fiscal_evidence, "legacy_text_search", lambda _: [])
    app = FastAPI()
    app.include_router(fiscal_evidence.router)
    app.include_router(fiscal_knowledge.router)
    client = TestClient(app, headers={"Authorization": "Bearer read-only"})
    base = "/api/b/v1"
    assert client.post(f"{base}/search", json={"query": "盐专卖"}).json()["status"] == "no_evidence"
    assert client.get(f"{base}/admin/proposals").status_code == 403
    spec = client.get(f"{base}/openapi.json").json()
    assert {(path, method, op["operationId"]) for path, methods in spec["paths"].items() for method, op in methods.items()} == {
        (f"{base}/search", "post", "b_search_evidence"),
        (f"{base}/evidence/{{evidence_id}}", "get", "b_get_evidence"),
    }

    apply_batch(database, "ontology", "initial")
    apply_batch(database, "facts", "baseline")
    before = apply_batch(database, "facts", "cross_document")
    body = {"query": "1942年食盐专卖谁主管", "release_id": before}
    original = client.post(f"{base}/search", json=body).json()
    assert original["status"] == "ok" and original["text_status"] == "no_hits"
    path = original["paths"][0]
    assert [node["label"] for node in path["nodes"]] == ["国民政府", "战时食盐专卖", "财政部盐务总局"]
    edges = path["edges"]
    assert len({edge["fact_id"] for edge in edges}) == 2
    assert [edge["qualifiers"]["time"] for edge in edges] == ["1942-01", "1942-10-05"]
    data = [client.get(f"{base}/evidence/{edge['evidence_ids'][0]}", params={"release_id": before}).json() for edge in edges]
    assert data[0]["source_doc_id"] != data[1]["source_doc_id"]
    assert "鹽務總局" in data[1]["reviewed_text"] and data[1]["excerpt"] != data[1]["reviewed_text"]
    statistical = client.post(f"{base}/search", json={"query": "食盐战时附加税"}).json()["paths"][0]["edges"][0]
    assert statistical["qualifiers"]["coverage_months"] == 3
    assert "全年同口径" in statistical["qualifiers"]["comparison_limit"]

    permit = {"query": "江西公卖店怎么开"}
    assert client.post(f"{base}/search", json=permit).json()["status"] == "no_evidence"
    extension = apply_batch(database, "extension", "extension")
    assert client.post(f"{base}/search", json=permit).json()["status"] == "no_evidence"
    after = apply_batch(database, "facts", "extension")
    updated = client.post(f"{base}/search", json=permit).json()
    assert updated["release_id"] == after
    assert {e["qualifiers"].get("sequence") for p in updated["paths"] for e in p["edges"]} == {None, 1, 2, 3}
    assert any(e["predicate_id"] == "requires_eligibility" for p in updated["paths"] for e in p["edges"])
    assert client.post(f"{base}/search", json={**permit, "release_id": before}).json()["status"] == "no_evidence"
    assert client.post(f"{base}/search", json=body).json() == original
    edge = next(e for p in updated["paths"] for e in p["edges"] if e["predicate_id"] == "requires_prerequisite")
    assert client.get(f"{base}/evidence/{edge['evidence_ids'][0]}", params={"release_id": extension}).status_code == 404
    absent = client.post(f"{base}/search", json={"query": "某家公卖店已经获准营业吗"}).json()
    assert absent["status"] == "no_evidence" and not absent["paths"]
    assert "具体店铺" in " ".join(absent["warnings"])

    def unavailable(_):
        raise OSError("test unavailable")

    monkeypatch.setattr(fiscal_evidence, "legacy_text_search", unavailable)
    degraded = client.post(f"{base}/search", json=body).json()
    assert degraded["status"] == "partial" and degraded["paths"] == original["paths"]

    duplicate = {k: data[0][k] for k in ("filename", "pdf_page_no", "paragraph_no", "excerpt")}
    supplemental = {**duplicate, "paragraph_no": 7, "excerpt": "仅供查看的正文线索"}
    monkeypatch.setattr(fiscal_evidence, "legacy_text_search", lambda _: [duplicate, supplemental, supplemental])
    combined = client.post(f"{base}/search", json=body).json()
    assert combined["paths"] == original["paths"]
    assert combined["text_status"] == "ok" and combined["text_hits"] == [supplemental]


def test_team_gateway_serves_fiscal_tools_alongside_history_mcp(tmp_path, monkeypatch):
    gateway = import_module("src.gateway.app")
    database = Store(tmp_path / "team.sqlite")
    apply_batch(database, "ontology", "initial")
    apply_batch(database, "facts", "baseline")
    apply_batch(database, "facts", "cross_document")
    monkeypatch.setenv("FISCAL_DB_PATH", str(database.path))
    monkeypatch.setenv("FISCAL_READ_TOKEN", "read-only")
    monkeypatch.setenv("HISTORY_MCP_WEBSITE_ORIGIN", "https://history.example")
    client = TestClient(gateway.create_app())
    assert client.get("/health").json()["service"] == "fiscal-history-gateway"
    assert client.app.state.history_mcp is not None
    assert client.post("/internal/nexent/chat", json={}).status_code == 422

    path = "/api/evidence/search"
    params = {"q": "1942年食盐专卖谁主管", "limit": 2}
    assert client.get(path, params=params).status_code == 401
    auth = {"Authorization": "Bearer read-only"}
    response = client.get(path, params=params, headers=auth)
    assert response.status_code == 200
    first, second = response.json()["results"]
    assert (first["subject"], first["object"], second["subject"], second["object"]) == (
        "国民政府", "战时食盐专卖", "战时食盐专卖", "财政部盐务总局",
    )
    assert first["url"].endswith("#page=111")
    assert second["url"].endswith("#page=12")
    assert client.get(path, params={"q": "某家公卖店已经获准营业吗"}, headers=auth).json() == {"results": []}
    whitelist = client.get("/api/b/v1/openapi.json", headers=auth).json()
    assert set(whitelist["paths"]) == {"/api/b/v1/search", "/api/b/v1/evidence/{evidence_id}"}


def test_standalone_health_and_whitelist_without_source_files(tmp_path, monkeypatch):
    from src.community.fiscal_knowledge.service import app

    monkeypatch.setenv("FISCAL_DB_PATH", str(tmp_path / "missing.sqlite"))
    monkeypatch.setenv("FISCAL_READ_TOKEN", "test-credential")
    client = TestClient(app, headers={"Authorization": "Bearer test-credential"})
    assert client.get("/health").status_code == 503
    assert client.get("/api/b/v1/admin/releases").status_code == 404
    spec = client.get("/api/b/v1/openapi.json").json()
    assert set(spec["paths"]) == {"/api/b/v1/search", "/api/b/v1/evidence/{evidence_id}"}


def test_contextual_alias_uses_only_reviewed_source():
    from src.community.fiscal_knowledge.models import EntityDraft
    from src.community.fiscal_knowledge.pipeline import resolve_entity

    ontology = Ontology.model_validate_json((ROOT / "ontology_initial.json").read_text(encoding="utf8"))
    mention = EntityDraft(label="国民党政府", type_id="polity")
    canonical = resolve_entity(EntityDraft(label="国民政府", type_id="polity"), ontology)
    assert resolve_entity(mention, ontology, ["republic-fiscal-history:page-111-p6"])["entity_id"] == canonical["entity_id"]
    assert resolve_entity(mention, ontology, ["jiangxi-salt-regulations:page-12-p2"])["entity_id"] != canonical["entity_id"]
    old = resolve_entity(EntityDraft(label="盐务稽核总所", type_id="agency"), ontology)
    current = resolve_entity(EntityDraft(label="盐务总局", type_id="agency"), ontology)
    assert old["entity_id"] != current["entity_id"]
