"""Reviewer-only fiscal ontology and release endpoints."""

import os
from pathlib import Path
from secrets import compare_digest
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from src.community.fiscal_knowledge.models import Annotation, PublishRequest
from src.community.fiscal_knowledge.storage import Conflict, Store

router = APIRouter(prefix="/api/b/v1/admin", tags=["Fiscal knowledge review"])
bearer = HTTPBearer(auto_error=False)


def reviewer(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> str:
    token = os.getenv("FISCAL_REVIEW_TOKEN")
    actor = os.getenv("FISCAL_REVIEWER_ID")
    if not (os.getenv("FISCAL_DB_PATH") and token and actor):
        raise HTTPException(503, "Fiscal review configuration is incomplete")
    if credentials is None:
        raise HTTPException(401, "Reviewer credential required", headers={"WWW-Authenticate": "Bearer"})
    if not compare_digest(credentials.credentials.encode(), token.encode()):
        raise HTTPException(403, "Reviewer credential rejected")
    return actor


Reviewer = Annotated[str, Depends(reviewer)]


def store() -> Store:
    return Store(Path(os.environ["FISCAL_DB_PATH"]))


@router.get("/proposals")
def list_proposals(
    actor: Reviewer,
    status: Literal["pending", "approved", "rejected"] | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    return {"items": store().candidates(status, limit, offset)}


@router.post("/proposals/{candidate_id}/decision")
def decide_proposal(candidate_id: str, decision: Annotation, actor: Reviewer):
    try:
        store().decide(candidate_id, decision, actor)
    except KeyError as exc:
        raise HTTPException(404, "Unknown candidate") from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"id": candidate_id, "status": decision.status}


@router.post("/releases", status_code=201)
def publish_release(request: PublishRequest, actor: Reviewer):
    try:
        release_id = store().publish(request, actor)
    except KeyError as exc:
        raise HTTPException(404, "Unknown candidate") from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"release_id": release_id}


@router.get("/releases")
def list_releases(actor: Reviewer):
    database = store()
    return {"current_release_id": database.current(), "items": database.releases()}


@router.get("/releases/{release_id}")
def get_release(release_id: str, actor: Reviewer):
    try:
        return store().release(None if release_id == "current" else release_id)
    except KeyError as exc:
        raise HTTPException(404, "Unknown release") from exc
