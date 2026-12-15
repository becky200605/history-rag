"""SQLite migrations, review and immutable release membership."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .models import Annotation, Extension, Ontology, PublishRequest
from .sources import digest

SCHEMA = """
CREATE TABLE evidence (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE entity (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE fact (
    id TEXT PRIMARY KEY, subject_id TEXT NOT NULL REFERENCES entity(id),
    object_id TEXT NOT NULL REFERENCES entity(id), payload TEXT NOT NULL
);
CREATE INDEX fact_subject ON fact(subject_id);
CREATE INDEX fact_object ON fact(object_id);
CREATE TABLE candidate (
    id TEXT PRIMARY KEY, base_release_id TEXT REFERENCES release(id), kind TEXT NOT NULL,
    body TEXT NOT NULL, provenance TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
    reviewer TEXT, reason TEXT, reviewed_at TEXT, published_release_id TEXT REFERENCES release(id)
);
CREATE TABLE candidate_evidence (
    candidate_id TEXT NOT NULL REFERENCES candidate(id), evidence_id TEXT NOT NULL REFERENCES evidence(id),
    PRIMARY KEY(candidate_id, evidence_id)
);
CREATE TABLE release (
    id TEXT PRIMARY KEY, parent_id TEXT REFERENCES release(id), ontology TEXT NOT NULL,
    publisher TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE release_fact_evidence (
    release_id TEXT NOT NULL REFERENCES release(id), fact_id TEXT NOT NULL REFERENCES fact(id),
    evidence_id TEXT NOT NULL REFERENCES evidence(id), PRIMARY KEY(release_id, fact_id, evidence_id)
);
CREATE TABLE current_release (singleton INTEGER PRIMARY KEY CHECK(singleton=1), id TEXT REFERENCES release(id));
INSERT INTO current_release VALUES (1, NULL);
"""


class Conflict(ValueError):
    """The proposed state transition conflicts with the current review or release."""


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Store:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connection(self, write=False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            db.execute("BEGIN IMMEDIATE" if write or version == 0 else "BEGIN")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute("PRAGMA user_version = 1")
            elif version != 1:
                raise Conflict(f"Unsupported fiscal database version: {version}")
            yield db
            db.commit()
        finally:
            db.close()

    @staticmethod
    def _current(db):
        return db.execute("SELECT id FROM current_release WHERE singleton=1").fetchone()[0]

    def current(self):
        with self.connection() as db:
            return self._current(db)

    def queue(self, base_id, candidates, provenance):
        ids = []
        with self.connection(write=True) as db:
            if self._current(db) != base_id:
                raise Conflict("The release changed while generating candidates")
            for kind, body, evidence in candidates:
                evidence_ids = [item["evidence_id"] for item in evidence]
                candidate_id = digest([base_id, kind, body, evidence_ids, provenance])
                db.execute(
                    "INSERT OR IGNORE INTO candidate(id,base_release_id,kind,body,provenance) VALUES (?,?,?,?,?)",
                    (candidate_id, base_id, kind, encode(body), encode(provenance)),
                )
                for item in evidence:
                    db.execute("INSERT OR IGNORE INTO evidence VALUES (?,?)", (item["evidence_id"], encode(item)))
                    db.execute("INSERT OR IGNORE INTO candidate_evidence VALUES (?,?)", (candidate_id, item["evidence_id"]))
                ids.append(candidate_id)
        return list(dict.fromkeys(ids))

    def candidates(self, status=None, limit=50, offset=0):
        with self.connection() as db:
            rows = db.execute(
                "SELECT * FROM candidate WHERE (? IS NULL OR status=?) ORDER BY rowid LIMIT ? OFFSET ?",
                (status, status, limit, offset),
            )
            result = []
            for row in rows:
                item = dict(row)
                item["body"] = json.loads(item["body"])
                item["provenance"] = json.loads(item["provenance"])
                item["evidence"] = [
                    json.loads(ev[0])
                    for ev in db.execute(
                        "SELECT e.payload FROM candidate_evidence ce JOIN evidence e ON e.id=ce.evidence_id WHERE ce.candidate_id=? ORDER BY e.id",
                        (item["id"],),
                    )
                ]
                result.append(item)
            return result

    def decide(self, candidate_id: str, decision: Annotation, reviewer: str):
        with self.connection(write=True) as db:
            row = db.execute("SELECT * FROM candidate WHERE id=?", (candidate_id,)).fetchone()
            if row is None:
                raise KeyError(candidate_id)
            if row["status"] != "pending":
                raise Conflict("Candidate already reviewed")
            if decision.status == "approved" and (row["kind"] == "unresolved_fact" or row["base_release_id"] != self._current(db)):
                raise Conflict("Resolve or regenerate the candidate before approval")
            db.execute(
                "UPDATE candidate SET status=?,reason=?,reviewer=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=?",
                (decision.status, decision.reason, reviewer, candidate_id),
            )

    def publish(self, request: PublishRequest, publisher: str):
        with self.connection(write=True) as db:
            parent = self._current(db)
            if parent != request.base_release_id:
                raise Conflict("Stale release base")
            candidates = []
            for cid in sorted(set(request.candidate_ids)):
                row = db.execute("SELECT * FROM candidate WHERE id=?", (cid,)).fetchone()
                if row is None:
                    raise KeyError(cid)
                if row["status"] != "approved" or row["published_release_id"] or row["base_release_id"] != parent:
                    raise Conflict("Only approved unpublished candidates from the current base can be published")
                candidates.append(row)
            ontology = self._ontology_for_release(db, parent, candidates)
            ids = [row["id"] for row in candidates]
            release_id = digest([parent, ontology.model_dump(), ids])
            db.execute(
                "INSERT INTO release(id,parent_id,ontology,publisher) VALUES (?,?,?,?)",
                (release_id, parent, encode(ontology.model_dump()), publisher),
            )
            db.execute(
                "INSERT INTO release_fact_evidence SELECT ?,fact_id,evidence_id FROM release_fact_evidence WHERE release_id=?",
                (release_id, parent),
            )
            for row in candidates:
                if row["kind"] == "facts":
                    self._publish_fact(db, release_id, row)
                db.execute("UPDATE candidate SET published_release_id=? WHERE id=?", (release_id, row["id"]))
            db.execute("UPDATE current_release SET id=? WHERE singleton=1", (release_id,))
            return release_id

    @staticmethod
    def _ontology_for_release(db, parent, candidates):
        if parent:
            base = Ontology.model_validate_json(db.execute("SELECT ontology FROM release WHERE id=?", (parent,)).fetchone()[0])
        else:
            if len(candidates) != 1 or candidates[0]["kind"] != "ontology":
                raise Conflict("First release requires one approved initial ontology")
            return Ontology.model_validate_json(candidates[0]["body"])
        for row in candidates:
            if row["kind"] == "extension":
                try:
                    base = Extension.model_validate_json(row["body"]).apply(base)
                except ValueError as exc:
                    raise Conflict("Conflicting ontology extension") from exc
            elif row["kind"] != "facts":
                raise Conflict("Invalid candidate for an existing release")
        return base

    @staticmethod
    def _publish_fact(db, release_id, candidate):
        fact = json.loads(candidate["body"])
        for entity in (fact["subject"], fact["object"]):
            db.execute("INSERT OR IGNORE INTO entity VALUES (?,?)", (entity["entity_id"], encode(entity)))
        db.execute(
            "INSERT OR IGNORE INTO fact VALUES (?,?,?,?)",
            (fact["fact_id"], fact["subject"]["entity_id"], fact["object"]["entity_id"], encode(fact)),
        )
        db.execute(
            "INSERT OR IGNORE INTO release_fact_evidence SELECT ?,?,evidence_id FROM candidate_evidence WHERE candidate_id=?",
            (release_id, fact["fact_id"], candidate["id"]),
        )

    def releases(self):
        with self.connection() as db:
            rows = db.execute(
                "SELECT r.id,r.parent_id,r.publisher,r.created_at, "
                "(SELECT json_extract(c.provenance,'$.batch') FROM candidate c "
                "WHERE c.published_release_id=r.id AND json_extract(c.provenance,'$.batch') IS NOT NULL "
                "ORDER BY c.id LIMIT 1) AS label FROM release r ORDER BY r.rowid DESC"
            )
            return [dict(row) for row in rows]

    def release(self, release_id=None):
        with self.connection() as db:
            release_id = self._current(db) if release_id is None else release_id
            row = db.execute("SELECT * FROM release WHERE id=?", (release_id,)).fetchone()
            if row is None:
                raise KeyError(release_id)
            result = dict(row)
            result["ontology"] = json.loads(result["ontology"])
            grouped = {}
            for entry in db.execute(
                "SELECT f.id,f.payload,e.payload FROM release_fact_evidence r JOIN fact f ON f.id=r.fact_id JOIN evidence e ON e.id=r.evidence_id WHERE r.release_id=? ORDER BY f.id,e.id",
                (release_id,),
            ):
                fact_id, fact_json, evidence_json = entry
                if fact_id not in grouped:
                    grouped[fact_id] = {**json.loads(fact_json), "evidence": []}
                grouped[fact_id]["evidence"].append(json.loads(evidence_json))
            result["facts"] = list(grouped.values())
            return result
