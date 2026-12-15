"""Read-only API-to-MCP operations over published fiscal knowledge."""

import os
from secrets import compare_digest
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import Field

from src.community.fiscal_knowledge.models import StrictModel
from src.community.fiscal_knowledge.query import find_evidence, legacy_text_search, search_release

from .fiscal_knowledge import bearer, store

router = APIRouter(prefix="/api/b/v1", tags=["Fiscal evidence"])


def require_reader(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    token = os.getenv("FISCAL_READ_TOKEN")
    if not token:
        raise HTTPException(503, "Fiscal reader configuration is incomplete")
    if credentials is None:
        raise HTTPException(401, "Reader credential required", headers={"WWW-Authenticate": "Bearer"})
    if not compare_digest(credentials.credentials.encode(), token.encode()):
        raise HTTPException(403, "Reader credential rejected")


Reader = Annotated[None, Depends(require_reader)]


class SearchRequest(StrictModel):
    query: Annotated[str, Field(min_length=1, max_length=300)]
    release_id: str | None = None
    entity_id: str | None = None
    max_hops: Annotated[int, Field(ge=1, le=2)] = 2
    limit: Annotated[int, Field(ge=1, le=10)] = 5


@router.post("/search", operation_id="b_search_evidence")
def search(request: SearchRequest, reader: Reader, http: Request) -> dict:
    """Search published fiscal facts and return directed paths with separately cited edges."""
    try:
        release = store().release(request.release_id)
    except KeyError as exc:
        if request.release_id is not None:
            raise HTTPException(404, "Unknown release") from exc
        return {"status": "no_evidence", "release_id": None, "text_status": "not_run", "paths": [], "text_hits": [], "warnings": ["暂无已发布版本。"]}
    result = search_release(
        release,
        request.query,
        entity_id=request.entity_id,
        max_hops=request.max_hops,
        limit=request.limit,
        text_search=None if getattr(http.app.state, "fiscal_graph_only", False) else legacy_text_search,
    )
    if not result["paths"] and result["text_status"] == "unavailable":
        result["status"] = "partial"
        result["warnings"].append("正文检索暂不可用。")
    return result


@router.get("/evidence/{evidence_id}", operation_id="b_get_evidence")
def evidence(evidence_id: str, reader: Reader, release_id: Annotated[str | None, Query()] = None) -> dict:
    """Retrieve the checked source, original OCR, page and image links for one published evidence ID."""
    try:
        return find_evidence(store().release(release_id), evidence_id)
    except KeyError as exc:
        raise HTTPException(404, "Unknown release or evidence") from exc


@router.get("/openapi.json", include_in_schema=False)
def tool_openapi(reader: Reader):
    allowed = {"b_search_evidence", "b_get_evidence"}
    routes = [route for route in router.routes if isinstance(route, APIRoute) and route.operation_id in allowed]
    return get_openapi(title="Fiscal history evidence", version="1.0.0", routes=routes)


@router.get("/browse", include_in_schema=False)
def browse(reader: Reader, release_id: str | None = None) -> dict:
    database = store()
    releases = database.releases()
    if not releases and release_id is None:
        return {"releases": [], "release_id": None, "entities": [], "concepts": []}
    try:
        release = database.release(release_id)
    except KeyError as exc:
        raise HTTPException(404, "Unknown release") from exc
    entities = {entity["entity_id"]: entity for fact in release["facts"] for entity in (fact["subject"], fact["object"])}
    return {
        "releases": releases,
        "release_id": release["id"],
        "entities": sorted(entities.values(), key=lambda entity: entity["label"]),
        "concepts": release["ontology"]["concepts"],
    }
