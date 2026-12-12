"""SQLite WAL storage and canonical JSON-LD export for Parallel Universe."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .policy import canonical_json

JSONLD_CONTEXT = {
    "@vocab": "https://parallel-universe.local/vocab#",
    "prov": "http://www.w3.org/ns/prov#",
    "schema": "https://schema.org/",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "id": "@id",
    "type": "@type",
    "MirrorSnapshot": "pu:MirrorSnapshot",
    "TwinBranch": "pu:TwinBranch",
    "TrialRun": "pu:TrialRun",
    "ComparisonReport": "pu:ComparisonReport",
    "RolloutProposal": "pu:RolloutProposal",
    "wasGeneratedBy": {"@id": "prov:wasGeneratedBy", "@type": "@id"},
    "createdAt": {"@id": "schema:dateCreated", "@type": "xsd:dateTime"},
}


class ParallelStore:
    """Persistent SQLite WAL ledger for mirrors, twin branches, trial runs, and events."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS mirrors (
                    mirror_id TEXT PRIMARY KEY,
                    source_dir TEXT NOT NULL,
                    twin_dir TEXT NOT NULL,
                    manifest_json TEXT NOT NULL,
                    fidelity_json TEXT,
                    created_at REAL NOT NULL,
                    status TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS branches (
                    branch_id TEXT PRIMARY KEY,
                    mirror_id TEXT NOT NULL,
                    branch_name TEXT NOT NULL,
                    branch_dir TEXT NOT NULL,
                    patch_json TEXT,
                    created_at REAL NOT NULL,
                    destroyed_at REAL,
                    status TEXT NOT NULL,
                    FOREIGN KEY (mirror_id) REFERENCES mirrors(mirror_id)
                );

                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    branch_id TEXT NOT NULL,
                    seed INTEGER NOT NULL,
                    fixture_name TEXT NOT NULL,
                    metrics_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    FOREIGN KEY (branch_id) REFERENCES branches(branch_id)
                );

                CREATE TABLE IF NOT EXISTS events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )

    def log_event(self, event_type: str, entity_id: str, payload: dict[str, Any]) -> int:
        now = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO events (event_type, entity_id, payload_json, created_at) VALUES (?, ?, ?, ?)",
                (event_type, entity_id, canonical_json(payload), now),
            )
            return int(cur.lastrowid)

    def save_mirror(
        self,
        mirror_id: str,
        source_dir: str,
        twin_dir: str,
        manifest: dict[str, Any],
        fidelity: dict[str, Any] | None = None,
        status: str = "active",
    ) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO mirrors
                (mirror_id, source_dir, twin_dir, manifest_json, fidelity_json, created_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mirror_id,
                    source_dir,
                    twin_dir,
                    canonical_json(manifest),
                    canonical_json(fidelity) if fidelity is not None else None,
                    now,
                    status,
                ),
            )
        self.log_event("mirror.saved", mirror_id, {"status": status, "twin_dir": twin_dir})

    def update_mirror_fidelity(self, mirror_id: str, fidelity: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE mirrors SET fidelity_json = ? WHERE mirror_id = ?",
                (canonical_json(fidelity), mirror_id),
            )
        self.log_event("mirror.fidelity_checked", mirror_id, fidelity)

    def get_mirror(self, mirror_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM mirrors WHERE mirror_id = ?", (mirror_id,)).fetchone()
            if not row:
                return None
            return {
                "mirror_id": row["mirror_id"],
                "source_dir": row["source_dir"],
                "twin_dir": row["twin_dir"],
                "manifest": json.loads(row["manifest_json"]),
                "fidelity": json.loads(row["fidelity_json"]) if row["fidelity_json"] else None,
                "created_at": row["created_at"],
                "status": row["status"],
            }

    def save_branch(
        self,
        branch_id: str,
        mirror_id: str,
        branch_name: str,
        branch_dir: str,
        patch: dict[str, Any] | None = None,
        status: str = "active",
    ) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO branches
                (branch_id, mirror_id, branch_name, branch_dir, patch_json, created_at, destroyed_at, status)
                VALUES (?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (
                    branch_id,
                    mirror_id,
                    branch_name,
                    branch_dir,
                    canonical_json(patch) if patch is not None else None,
                    now,
                    status,
                ),
            )
        self.log_event("branch.created", branch_id, {"mirror_id": mirror_id, "branch_name": branch_name})

    def update_branch_patch(self, branch_id: str, patch: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE branches SET patch_json = ? WHERE branch_id = ?",
                (canonical_json(patch), branch_id),
            )
        self.log_event("branch.patched", branch_id, patch)

    def mark_branch_destroyed(self, branch_id: str) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "UPDATE branches SET status = 'destroyed', destroyed_at = ? WHERE branch_id = ?",
                (now, branch_id),
            )
        self.log_event("branch.destroyed", branch_id, {"destroyed_at": now})

    def get_branch(self, branch_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM branches WHERE branch_id = ?", (branch_id,)).fetchone()
            if not row:
                return None
            return {
                "branch_id": row["branch_id"],
                "mirror_id": row["mirror_id"],
                "branch_name": row["branch_name"],
                "branch_dir": row["branch_dir"],
                "patch": json.loads(row["patch_json"]) if row["patch_json"] else None,
                "created_at": row["created_at"],
                "destroyed_at": row["destroyed_at"],
                "status": row["status"],
            }

    def save_run(
        self,
        run_id: str,
        branch_id: str,
        seed: int,
        fixture_name: str,
        metrics: dict[str, Any],
    ) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO runs
                (run_id, branch_id, seed, fixture_name, metrics_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (run_id, branch_id, seed, fixture_name, canonical_json(metrics), now),
            )
        self.log_event("run.completed", run_id, {"branch_id": branch_id, "seed": seed, "fixture": fixture_name})

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if not row:
                return None
            return {
                "run_id": row["run_id"],
                "branch_id": row["branch_id"],
                "seed": row["seed"],
                "fixture_name": row["fixture_name"],
                "metrics": json.loads(row["metrics_json"]),
                "created_at": row["created_at"],
            }

    def list_summary(self) -> dict[str, Any]:
        with self._connect() as conn:
            mirrors = [dict(r) for r in conn.execute("SELECT mirror_id, source_dir, status, created_at FROM mirrors ORDER BY created_at DESC").fetchall()]
            branches = [dict(r) for r in conn.execute("SELECT branch_id, mirror_id, branch_name, status, created_at FROM branches ORDER BY created_at DESC").fetchall()]
            runs = [dict(r) for r in conn.execute("SELECT run_id, branch_id, seed, fixture_name, created_at FROM runs ORDER BY created_at DESC").fetchall()]
            event_count = conn.execute("SELECT COUNT(*) AS c FROM events").fetchone()["c"]
        return {
            "mirrors": mirrors,
            "branches": branches,
            "runs": runs,
            "event_count": int(event_count),
        }

    def export_jsonld(self, entity_type: str = "LedgerExport", payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Export ledger or comparison payload as canonical JSON-LD."""
        summary = self.list_summary()
        with self._connect() as conn:
            events = [
                {
                    "@id": f"urn:pu:event:{r['event_id']}",
                    "@type": "prov:Activity",
                    "eventType": r["event_type"],
                    "entityId": r["entity_id"],
                    "payload": json.loads(r["payload_json"]),
                    "createdAt": r["created_at"],
                }
                for r in conn.execute("SELECT * FROM events ORDER BY event_id ASC").fetchall()
            ]
        doc: dict[str, Any] = {
            "@context": JSONLD_CONTEXT,
            "@id": f"urn:pu:{entity_type.lower()}:{int(time.time())}",
            "@type": entity_type,
            "summary": summary,
            "events": events,
        }
        if payload is not None:
            doc["result"] = payload
        return doc
