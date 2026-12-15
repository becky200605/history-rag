import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.community.fiscal_knowledge.models import Annotation, FactDraft, Ontology, PublishRequest
from src.community.fiscal_knowledge.pipeline import ask_model, build_candidates, resolve_entity
from src.community.fiscal_knowledge.review_api import router
from src.community.fiscal_knowledge.sources import ROOT, Corpus
from src.community.fiscal_knowledge.storage import Conflict, Store


def reviewed_corpus():
    try:
        return Corpus()
    except FileNotFoundError:
        pytest.skip("Provide the team-authorized fiscal source fixtures via FISCAL_SOURCE_DIR.")

def replay(store, kind, stage):
    rid = store.current()
    base = Ontology.model_validate(store.release(rid)["ontology"]) if rid else None
    data = json.loads((ROOT / f"{kind}_{stage}.json").read_text(encoding="utf-8"))
    candidates = list(build_candidates(kind, data, reviewed_corpus().evidence(stage), base))
    return store.queue(rid, candidates, {"mode": "replay"})


def approve(store, candidates):
    for cid in candidates:
        store.decide(cid, Annotation(status="approved", reason="测试夹具审核"), "test-reviewer")


def publish(store, candidates):
    return store.publish(PublishRequest(base_release_id=store.current(), candidate_ids=candidates), "test-reviewer")


def test_five_page_sources_and_location():
    corpus = reviewed_corpus()
    assert [page.pdf_page_no for page in corpus.pages] == [111, 112, 113, 12, 36]
    assert len(corpus.evidence("baseline")) == 3
    assert len(corpus.evidence("extension")) == 3
    evidence = next(iter(corpus.evidence("cross_document").values()))
    assert evidence["paragraph_id"] == "page-12-p2"
    assert evidence["locator_url"].endswith("?pdf_page_no=12&paragraph_no=2")
    assert "施行細則" in evidence["excerpt"]
    assert evidence["bbox"]


def test_source_revalidation_checks_snapshot():
    corpus = reviewed_corpus()
    page = next(page for page in corpus.pages if page.pdf_page_no == 12)
    assert corpus.evidence("cross_document", lambda *_: page.model_dump())
    drifted = page.model_dump()
    drifted["paragraphs"][0]["text"] = "changed"
    with pytest.raises(ValueError, match="Source changed"):
        corpus.evidence("cross_document", lambda *_: drifted)


def test_distinct_stages_and_release_history(tmp_path):
    store = Store(tmp_path / "fiscal.sqlite")
    with pytest.raises(ValueError, match="Publish an ontology"):
        replay(store, "facts", "baseline")
    initial = replay(store, "ontology", "initial")
    assert replay(store, "ontology", "initial") == initial
    with pytest.raises(Conflict):
        publish(store, initial)
    approve(store, initial)
    with pytest.raises(KeyError):
        store.release()
    first = publish(store, initial)
    base = replay(store, "facts", "baseline")
    assert len(base) == 3
    approve(store, base)
    second = publish(store, base)
    cross = replay(store, "facts", "cross_document")
    approve(store, cross)
    third = publish(store, cross)
    facts = {fact["predicate_id"]: fact for fact in store.release(third)["facts"]}
    assert facts["introduced"]["object"]["entity_id"] == facts["supervised_by"]["subject"]["entity_id"]
    assert facts["introduced"]["evidence"][0]["source_doc_id"] != facts["supervised_by"]["evidence"][0]["source_doc_id"]
    assert facts["measures"]["qualifiers"]["coverage"].startswith("1943-10")
    assert len(store.release(second)["facts"]) == 3
    assert not store.release(first)["facts"]
    extension = replay(store, "extension", "extension")
    approve(store, extension)
    assert "business_permission" not in {x["id"] for x in store.release()["ontology"]["concepts"]}
    fourth = publish(store, extension)
    final = replay(store, "facts", "extension")
    approve(store, final)
    fifth = publish(store, final)
    assert len(store.release(fifth)["facts"]) == 10
    assert len(store.release(fourth)["facts"]) == 5
    assert "business_permission" not in {x["id"] for x in store.release(third)["ontology"]["concepts"]}
    assert store.releases()[0]["id"] == fifth


def test_rejected_candidate_and_stale_base_are_atomic(tmp_path):
    store = Store(tmp_path / "fiscal.sqlite")
    initial = replay(store, "ontology", "initial")
    approve(store, initial)
    first = publish(store, initial)
    facts = replay(store, "facts", "baseline")
    approve(store, facts[:1])
    store.decide(facts[1], Annotation(status="rejected", reason="核对不符"), "test-reviewer")
    with pytest.raises(Conflict):
        publish(store, facts)
    assert store.current() == first
    second = publish(store, facts[:1])
    with pytest.raises(Conflict, match="Stale"):
        store.publish(PublishRequest(base_release_id=first, candidate_ids=facts[:1]), "test-reviewer")
    assert store.current() == second
    assert len(store.release(second)["facts"]) == 1


def test_invalid_model_anchors_qualifiers_and_ontology():
    sources = reviewed_corpus().evidence("initial")
    initial = json.loads((ROOT / "ontology_initial.json").read_text(encoding="utf-8"))
    initial["relations"][0]["domain"] = "unknown"
    with pytest.raises(ValueError, match="domain"):
        list(build_candidates("ontology", initial, sources, None))
    initial["relations"][0]["domain"] = "institution"
    initial["concepts"][0]["evidence"] = ["invented"]
    with pytest.raises(ValueError, match="outside"):
        list(build_candidates("ontology", initial, sources, None))
    initial["concepts"][0]["evidence"] = [next(iter(sources))]
    ontology = Ontology.model_validate(initial)
    draft = json.loads((ROOT / "facts_baseline.json").read_text(encoding="utf-8"))
    draft["facts"][0]["qualifiers"].pop("time")
    items = list(build_candidates("facts", draft, sources, ontology))
    assert items[0][0] == "unresolved_fact"
    assert items[1][0] == "facts"
    fact = FactDraft.model_validate(draft["facts"][1])
    other = fact.subject.model_copy(update={"label": "未证实的同名机构", "term_id": "national_government"})
    with pytest.raises(ValueError, match="Invalid term"):
        resolve_entity(other, ontology)


def test_model_adapter_selects_distinct_schemas(monkeypatch):
    import src.models.factory as factory

    calls = []

    class FakeModel:
        def with_structured_output(self, schema):
            self.schema = schema
            calls.append(schema.__name__)
            return self

        def invoke(self, prompt):
            assert "史料" in prompt[0][1]
            names = {"Ontology": "ontology_initial", "FactBatch": "facts_baseline", "Extension": "extension_extension"}
            return self.schema.model_validate_json((ROOT / f"{names[self.schema.__name__]}.json").read_text(encoding="utf8"))

    monkeypatch.setattr(factory, "create_chat_model", lambda _: FakeModel())
    ontology = Ontology.model_validate(ask_model("ontology", reviewed_corpus().evidence("initial"), None, "fake"))
    ask_model("facts", reviewed_corpus().evidence("baseline"), ontology, "fake")
    ask_model("extension", reviewed_corpus().evidence("extension"), ontology, "fake")
    assert calls == ["Ontology", "FactBatch", "Extension"]


def test_review_api_auth_publish_history_and_errors(tmp_path, monkeypatch):
    path = tmp_path / "fiscal.sqlite"
    monkeypatch.setenv("FISCAL_DB_PATH", str(path))
    monkeypatch.setenv("FISCAL_REVIEW_TOKEN", "test-token")
    monkeypatch.setenv("FISCAL_REVIEWER_ID", "reviewer")
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    url = "/api/b/v1/admin"
    auth = {"Authorization": "Bearer test-token"}
    assert client.get(f"{url}/proposals").status_code == 401
    assert client.get(f"{url}/proposals", headers={"Authorization": "Bearer wrong"}).status_code == 403
    [cid] = replay(Store(path), "ontology", "initial")
    assert client.get(f"{url}/proposals?status=pending", headers=auth).json()["items"][0]["id"] == cid
    assert client.get(f"{url}/releases/current", headers=auth).status_code == 404
    assert client.post(f"{url}/releases", json={"candidate_ids": [cid]}, headers=auth).status_code == 409
    decision = client.post(f"{url}/proposals/{cid}/decision", json={"status": "approved", "reason": "test"}, headers=auth)
    assert decision.status_code == 200
    release = client.post(f"{url}/releases", json={"candidate_ids": [cid]}, headers=auth)
    assert release.status_code == 201
    rid = release.json()["release_id"]
    assert client.get(f"{url}/releases/current", headers=auth).json()["id"] == rid
    assert client.get(f"{url}/releases/{rid}", headers=auth).json()["publisher"] == "reviewer"


def test_entity_alias_scoped_by_historical_identity():
    from src.community.fiscal_knowledge.models import EntityDraft

    data = json.loads((ROOT / "ontology_initial.json").read_text(encoding="utf-8"))
    source = next(term for term in data["terms"] if term["id"] == "salt_bureau")
    source["identity_period"] = "1942"
    data["terms"].append({**source, "id": "other_bureau", "identity_period": "1932"})
    ontology = Ontology.model_validate(data)
    mention = EntityDraft(label="鹽務總局", type_id="agency")
    with pytest.raises(ValueError, match="identity scope"):
        resolve_entity(mention, ontology)
    before = resolve_entity(mention.model_copy(update={"identity_period": "1932"}), ontology)
    after = resolve_entity(mention.model_copy(update={"identity_period": "1942"}), ontology)
    assert (before["term_id"], after["term_id"]) == ("other_bureau", "salt_bureau")
    assert before["entity_id"] != after["entity_id"]


def test_publish_rolls_back_after_writes(tmp_path, monkeypatch):
    store = Store(tmp_path / "fiscal.sqlite")
    initial = replay(store, "ontology", "initial")
    approve(store, initial)
    initial_release = publish(store, initial)
    candidates = replay(store, "facts", "baseline")
    approve(store, candidates)
    real_publish = Store._publish_fact

    def fail_after_write(db, release_id, candidate):
        real_publish(db, release_id, candidate)
        raise RuntimeError("injected after fact insert")

    with monkeypatch.context() as patch:
        patch.setattr(Store, "_publish_fact", staticmethod(fail_after_write))
        with pytest.raises(RuntimeError, match="injected"):
            publish(store, candidates)
    assert store.current() == initial_release
    assert len(store.releases()) == 1
    assert all(row["published_release_id"] is None for row in store.candidates() if row["id"] in candidates)
    assert len(store.release(publish(store, candidates))["facts"]) == 3


def test_model_audit_records_prompt_raw_and_parsed_output(tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage

    import src.models.factory as factory

    initial = Ontology.model_validate_json((ROOT / "ontology_initial.json").read_text(encoding="utf-8"))

    class Model:
        model_name = "audit-test-model"

        def with_structured_output(self, schema, *, include_raw):
            assert schema is Ontology and include_raw is True
            return self

        def invoke(self, messages):
            assert "鹽" in messages[1][1]
            return {"raw": AIMessage(content="raw trace"), "parsed": initial, "parsing_error": None}

    monkeypatch.setattr(factory, "create_chat_model", lambda _: Model())
    path = tmp_path / "audit.json"
    assert ask_model("ontology", reviewed_corpus().evidence("initial"), None, "test", path) == initial.model_dump()
    log = json.loads(path.read_text(encoding="utf-8"))
    assert log["provider_model"] == "audit-test-model"
    assert log["raw"]["content"] == "raw trace"
    assert log["schema_status"] == "passed"
    assert log["parsed"] == initial.model_dump(mode="json")
    with pytest.raises(FileExistsError):
        ask_model("ontology", reviewed_corpus().evidence("initial"), None, "test", path)
