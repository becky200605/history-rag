"""Adapt published B-module facts to the graph contract used by the team's history MCP."""

from typing import Annotated

from fastapi import APIRouter, Query

from src.community.fiscal_knowledge.evidence_api import Reader, store
from src.community.fiscal_knowledge.query import search_release
from src.gateway.history_sources import GraphEvidence, GraphSearchResult

router = APIRouter()


@router.get("/api/evidence/search", include_in_schema=False)
def search_history_graph(
    reader: Reader,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    limit: Annotated[int, Query(ge=1, le=10)] = 5,
) -> GraphSearchResult:
    try:
        release = store().release()
    except KeyError:
        return GraphSearchResult(results=[])

    found = search_release(release, q, limit=limit, text_search=None)
    facts = {fact["fact_id"]: fact for fact in release["facts"]}
    results = {}
    for path in found["paths"]:
        for edge in path["edges"]:
            fact = facts[edge["fact_id"]]
            for evidence in fact["evidence"]:
                key = (fact["fact_id"], evidence["evidence_id"])
                results[key] = GraphEvidence(
                    evidence_id=evidence["evidence_id"],
                    title=evidence["source_title"],
                    text=evidence.get("reviewed_text") or evidence["excerpt"],
                    url=evidence["pdf_url"],
                    subject=fact["subject"]["label"],
                    predicate=edge["label"],
                    object=fact["object"]["label"],
                    qualifiers=edge["qualifiers"],
                    release_id=release["id"],
                )
                if len(results) == limit:
                    return GraphSearchResult(results=list(results.values()))
    return GraphSearchResult(results=list(results.values()))
