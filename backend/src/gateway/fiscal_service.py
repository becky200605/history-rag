"""Standalone B-module API for Nexent. The full Gateway remains available separately."""

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException

from .routers import fiscal_evidence

app = FastAPI(title="Fiscal history evidence", docs_url=None, redoc_url=None, openapi_url=None)
app.state.fiscal_graph_only = True
app.include_router(fiscal_evidence.router)


@app.get("/health")
def health():
    path = os.getenv("FISCAL_DB_PATH")
    if not (path and Path(path).is_file() and os.getenv("FISCAL_READ_TOKEN")):
        raise HTTPException(503, "Fiscal release database or reader configuration is missing")
    if not fiscal_evidence.store().current():
        raise HTTPException(503, "Fiscal release database has no published version")
    return {"status": "healthy", "service": "fiscal-history"}
