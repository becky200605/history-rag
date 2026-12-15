"""Validate the existing reviewed releases over HTTP without calling any model."""

import argparse
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8001")
    parser.add_argument("--versions", type=Path, required=True)
    args = parser.parse_args()
    token = os.environ["FISCAL_READ_TOKEN"]
    versions = {
        item["version"]: item["release_id"]
        for item in json.loads(args.versions.read_text(encoding="utf-8"))["releases"]
    }

    def call(path, payload=None, *, auth=token, expected=200):
        headers = {} if auth is None else {"Authorization": f"Bearer {auth}"}
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json; charset=utf-8"
        request = Request(args.base.rstrip("/") + path, data=data, headers=headers)
        try:
            with urlopen(request, timeout=12) as response:
                assert response.status == expected
                return json.load(response)
        except HTTPError as error:
            if error.code != expected:
                raise
            return json.load(error)

    base = "/api/b/v1"
    assert call("/health", auth=None)["status"] == "healthy"
    call(base + "/openapi.json", auth=None, expected=401)
    call(base + "/openapi.json", auth=token + "-invalid", expected=403)
    schema = call(base + "/openapi.json")
    assert {
        (path, method, operation["operationId"])
        for path, methods in schema["paths"].items()
        for method, operation in methods.items()
    } == {
        (base + "/search", "post", "b_search_evidence"),
        (base + "/evidence/{evidence_id}", "get", "b_get_evidence"),
    }

    def search(query, version):
        return call(base + "/search", {"query": query, "release_id": versions[version], "max_hops": 2, "limit": 10})

    chain_query = "1942年食盐专卖谁主管"
    old = search(chain_query, "0.2")
    chain = old["paths"][0]
    assert [node["label"] for node in chain["nodes"]] == ["国民政府", "战时食盐专卖", "财政部盐务总局"]
    assert len({edge["fact_id"] for edge in chain["edges"]}) == 2
    assert [edge["qualifiers"]["time"] for edge in chain["edges"]] == ["1942-01", "1942-10-05"]
    sources = []
    for index, edge in enumerate(chain["edges"]):
        path = f"{base}/evidence/{edge['evidence_ids'][0]}?" + urlencode({"release_id": old["release_id"]})
        evidence = call(path)
        assert evidence["pdf_page_no"] == (111, 12)[index]
        assert evidence["pdf_url"].endswith(f"#page={evidence['pdf_page_no']}")
        assert evidence["excerpt"] and evidence["paragraph_id"]
        sources.append(evidence["source_doc_id"])
    assert len(set(sources)) == 2

    permit = "江西公卖店怎么开"
    assert search(permit, "0.2")["status"] == "no_evidence"
    assert search(permit, "0.3-ontology")["status"] == "no_evidence"
    edges = [edge for path in search(permit, "0.3")["paths"] for edge in path["edges"]]
    assert {edge["qualifiers"].get("sequence") for edge in edges} == {None, 1, 2, 3}
    assert any(edge["predicate_id"] == "requires_eligibility" for edge in edges)
    assert search(chain_query, "0.2")["paths"] == old["paths"]
    negative = search("某家公卖店已经获准营业吗", "0.3")
    assert negative["status"] == "no_evidence" and not negative["paths"]
    observation = search("食盐战时附加税", "0.3")["paths"][0]["edges"][0]["qualifiers"]
    assert observation["coverage_months"] == 3 and "全年同口径" in observation["comparison_limit"]
    print("PASS: health, credentials, whitelist, two-hop evidence, release comparison, negative case, tax coverage.")


if __name__ == "__main__":
    main()
