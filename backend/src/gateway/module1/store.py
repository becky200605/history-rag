"""Small transactional store for module-one assets and audit history."""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def db_path() -> Path:
    default = Path(__file__).resolve().parents[3] / ".module1-data" / "module1.sqlite3"
    return Path(os.getenv("MODULE1_DB", str(default)))


@contextmanager
def connection():
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=20)
    db.row_factory = sqlite3.Row
    try:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS assets (
          id TEXT PRIMARY KEY, kind TEXT NOT NULL, document_id TEXT,
          current_version INTEGER NOT NULL, payload TEXT NOT NULL,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS assets_kind_doc ON assets(kind, document_id);
        CREATE TABLE IF NOT EXISTS upload_digests (
          sha256 TEXT PRIMARY KEY, filename TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS revisions (
          asset_id TEXT NOT NULL, version INTEGER NOT NULL,
          payload TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL,
          created_at TEXT NOT NULL, PRIMARY KEY(asset_id, version)
        );
        """)
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def put(kind: str, payload: dict, document_id: str | None, actor: str,
        reason: str, asset_id: str | None = None,
        expected_version: int | None = None) -> dict:
    asset_id = asset_id or str(uuid.uuid4())
    stamp = now()
    with connection() as db:
        row = db.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
        if row:
            if row["kind"] != kind:
                raise ValueError("资产类型不能改变")
            if expected_version is None or row["current_version"] != expected_version:
                raise ValueError("版本冲突，请重新读取当前版本")
            version = row["current_version"] + 1
            db.execute("UPDATE assets SET current_version=?,payload=?,updated_at=? WHERE id=?",
                       (version, json.dumps(payload, ensure_ascii=False), stamp, asset_id))
        else:
            if expected_version is not None:
                raise ValueError("资产不存在，不能按已有版本修订")
            version = 1
            db.execute("INSERT INTO assets VALUES (?,?,?,?,?,?,?)",
                       (asset_id, kind, document_id, version,
                        json.dumps(payload, ensure_ascii=False), stamp, stamp))
        db.execute("INSERT INTO revisions VALUES (?,?,?,?,?,?)",
                   (asset_id, version, json.dumps(payload, ensure_ascii=False), actor, reason, stamp))
    return {"asset_id": asset_id, "kind": kind, "document_id": document_id,
            "version": version, "payload": payload, "actor": actor,
            "reason": reason, "updated_at": stamp}


def get(asset_id: str, version: int | None = None) -> dict | None:
    with connection() as db:
        row = db.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
        if not row:
            return None
        if version is None:
            version = row["current_version"]
        rev = db.execute("SELECT * FROM revisions WHERE asset_id=? AND version=?",
                         (asset_id, version)).fetchone()
        if not rev:
            return None
        return {"asset_id": asset_id, "kind": row["kind"],
                "document_id": row["document_id"], "version": version,
                "current_version": row["current_version"],
                "superseded": version != row["current_version"],
                "payload": json.loads(rev["payload"]), "actor": rev["actor"],
                "reason": rev["reason"], "updated_at": rev["created_at"]}


def list_assets(kind: str | None = None, document_id: str | None = None,
                limit: int = 100) -> list[dict]:
    query = "SELECT id FROM assets WHERE 1=1"
    args: list = []
    if kind:
        query += " AND kind=?"
        args.append(kind)
    if document_id:
        query += " AND document_id=?"
        args.append(document_id)
    query += " ORDER BY updated_at DESC LIMIT ?"
    args.append(min(max(limit, 1), 500))
    with connection() as db:
        ids = [r[0] for r in db.execute(query, args)]
    return [get(asset_id) for asset_id in ids]


def find_digest(sha256: str) -> str | None:
    with connection() as db:
        row = db.execute("SELECT filename FROM upload_digests WHERE sha256=?", (sha256,)).fetchone()
    return row[0] if row else None


def record_digest(sha256: str, filename: str) -> None:
    with connection() as db:
        db.execute("INSERT OR IGNORE INTO upload_digests VALUES (?,?,?)", (sha256, filename, now()))
