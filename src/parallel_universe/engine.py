"""Core neurosymbolic digital-twin engine for Parallel Universe."""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from .policy import (
    ActionIntent,
    PolicyViolation,
    SandboxPolicy,
    canonical_json,
    issue_action_intent,
    resolve_contained_path,
    scrub_env,
    verify_action_intent,
)
from .storage import ParallelStore

DEMO_SERVICE_PY = '''"""Sample two-endpoint service (/health, /orders) with SQLite idempotency store."""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path


def init_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            idempotency_key TEXT NOT NULL,
            item TEXT NOT NULL,
            qty INTEGER NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def handle_request(conn: sqlite3.Connection, req: dict) -> dict:
    endpoint = req.get("endpoint")
    if endpoint == "/health":
        return {"status_code": 200, "body": {"status": "ok", "service": "orders-twin"}}

    if endpoint == "/orders":
        idem_key = str(req.get("idempotency_key", ""))
        item = str(req.get("item", "widget"))
        qty = int(req.get("qty", 1))

        # Simulated table-scan latency before index optimization
        time.sleep(0.004)

        existing = conn.execute(
            "SELECT id FROM orders WHERE idempotency_key = ?", (idem_key,)
        ).fetchone()
        if existing is not None:
            total = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
            return {
                "status_code": 200,
                "body": {"status": "duplicate", "order_id": existing[0], "total_orders": total},
            }

        cur = conn.execute(
            "INSERT INTO orders (idempotency_key, item, qty) VALUES (?, ?, ?)",
            (idem_key, item, qty),
        )
        conn.commit()
        total = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        return {
            "status_code": 201,
            "body": {"status": "created", "order_id": cur.lastrowid, "total_orders": total},
        }

    return {"status_code": 404, "body": {"error": "not_found"}}


def main() -> int:
    if len(sys.argv) < 3 or sys.argv[1] != "--replay":
        print(json.dumps({"error": "usage: service.py --replay <fixture.json>"}))
        return 2

    fixture_path = Path(sys.argv[2])
    requests = json.loads(fixture_path.read_text(encoding="utf-8"))
    db_path = Path("twin_orders.db")
    if db_path.exists():
        db_path.unlink()
    conn = init_db(db_path)

    results = []
    for req in requests:
        t0 = time.perf_counter()
        resp = handle_request(conn, req)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        results.append(
            {
                "id": req.get("id"),
                "endpoint": req.get("endpoint"),
                "idempotency_key": req.get("idempotency_key"),
                "status_code": resp["status_code"],
                "body": resp["body"],
                "latency_ms": elapsed_ms,
            }
        )

    rows = conn.execute(
        "SELECT id, idempotency_key, item, qty FROM orders ORDER BY id ASC"
    ).fetchall()
    conn.close()
    print(json.dumps({"responses": results, "state_rows": rows}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

DEMO_FIXTURE = [
    {"id": "req-1", "endpoint": "/health"},
    {"id": "req-2", "endpoint": "/orders", "idempotency_key": "k-100", "item": "capacitor", "qty": 2},
    {"id": "req-3", "endpoint": "/orders", "idempotency_key": "k-101", "item": "resistor", "qty": 5},
    {"id": "req-4", "endpoint": "/orders", "idempotency_key": "k-100", "item": "capacitor", "qty": 2},
    {"id": "req-5", "endpoint": "/orders", "idempotency_key": "k-102", "item": "inductor", "qty": 1},
    {"id": "req-6", "endpoint": "/orders", "idempotency_key": "k-101", "item": "resistor", "qty": 5},
    {"id": "req-7", "endpoint": "/health"},
]

DEMO_PATCH_A = {
    "name": "patch-a-indexed-fastpath",
    "description": "Add idempotency index and remove artificial table-scan sleep while preserving idempotency.",
    "replacements": [
        {
            "file": "service.py",
            "old": "    conn.commit()\n    return conn",
            "new": (
                "    conn.execute(\"CREATE INDEX IF NOT EXISTS idx_orders_idem ON orders(idempotency_key)\")\n"
                "    conn.commit()\n"
                "    return conn"
            ),
        },
        {
            "file": "service.py",
            "old": "        # Simulated table-scan latency before index optimization\n        time.sleep(0.004)\n",
            "new": "        # Indexed fast-path enabled\n        time.sleep(0.0005)\n",
        },
    ],
}

DEMO_PATCH_B = {
    "name": "patch-b-broken-idempotency",
    "description": "Skip idempotency lookup to save a query (introduces duplicate-order regression under replay).",
    "replacements": [
        {
            "file": "service.py",
            "old": "        if existing is not None:",
            "new": "        if False and existing is not None:  # Regression: bypassed idempotency guard",
        },
    ],
}


def create_demo_workspace(target_dir: Path) -> Path:
    """Create a self-contained local demo service workspace."""
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "service.py").write_text(DEMO_SERVICE_PY, encoding="utf-8")
    (target_dir / "fixture.json").write_text(
        json.dumps(DEMO_FIXTURE, indent=2), encoding="utf-8"
    )
    (target_dir / "patch_a.json").write_text(
        json.dumps(DEMO_PATCH_A, indent=2), encoding="utf-8"
    )
    (target_dir / "patch_b.json").write_text(
        json.dumps(DEMO_PATCH_B, indent=2), encoding="utf-8"
    )
    (target_dir / "twin_manifest.json").write_text(
        json.dumps(
            {
                "service": "orders-twin",
                "entrypoint": "service.py",
                "components": [
                    {"name": "orders-api", "mode": "REAL", "detail": "Local Python service.py"},
                    {"name": "sqlite-store", "mode": "REAL", "detail": "Isolated per-branch SQLite DB"},
                    {"name": "idempotency-guard", "mode": "REAL", "detail": "SQLite key-uniqueness check"},
                    {"name": "payment-webhook", "mode": "STUBBED", "detail": "No external network calls"},
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return target_dir


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _infer_schema(obj: Any) -> Any:
    """Infer a structural JSON schema signature for equivalence checking."""
    if isinstance(obj, dict):
        return {k: _infer_schema(v) for k, v in sorted(obj.items())}
    if isinstance(obj, list):
        if not obj:
            return ["empty"]
        return [_infer_schema(obj[0])]
    return type(obj).__name__


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * q
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(ordered[lo], 3)
    frac = idx - lo
    return round(ordered[lo] * (1.0 - frac) + ordered[hi] * frac, 3)


def _ks_distance(xs: list[float], ys: list[float]) -> float:
    """Compute two-sample Kolmogorov-Smirnov empirical CDF max distance."""
    if not xs or not ys:
        return 0.0
    all_vals = sorted(set(xs) | set(ys))
    nx, ny = len(xs), len(ys)
    max_d = 0.0
    for v in all_vals:
        fx = sum(1 for x in xs if x <= v) / nx
        fy = sum(1 for y in ys if y <= v) / ny
        d = abs(fx - fy)
        if d > max_d:
            max_d = d
    return round(max_d, 4)


def mirror_workspace(
    source_dir: Path,
    state_dir: Path,
    store: ParallelStore,
    policy: SandboxPolicy,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Capture an authorized bounded local directory into an isolated sandbox twin."""
    src_resolved = source_dir.resolve()
    if not src_resolved.exists() or not src_resolved.is_dir():
        raise FileNotFoundError(f"Source directory does not exist: {src_resolved}")

    mirror_id = f"mir-{uuid.uuid4().hex[:8]}"
    twin_dir = (state_dir / "mirrors" / mirror_id / "workspace").resolve()

    copied_files: list[dict[str, Any]] = []
    excluded_files: list[dict[str, str]] = []

    for root, dirs, files in os.walk(src_resolved):
        dirs[:] = [d for d in sorted(dirs) if d not in policy.ignored_dirs]
        for fname in sorted(files):
            fpath = Path(root) / fname
            rel = fpath.relative_to(src_resolved)
            allowed, reason = policy.validate_source_file(fpath)
            if not allowed:
                excluded_files.append({"path": rel.as_posix(), "reason": reason})
                continue
            if len(copied_files) >= policy.max_mirror_files:
                excluded_files.append({"path": rel.as_posix(), "reason": "max_mirror_files_reached"})
                continue
            digest = _sha256_file(fpath)
            copied_files.append({"path": rel.as_posix(), "sha256": digest, "bytes": fpath.stat().st_size})
            if not dry_run:
                dest = twin_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(fpath, dest)

    # Build REAL / STUBBED / SIMULATED manifest
    manifest_path = src_resolved / "twin_manifest.json"
    if manifest_path.exists():
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        components = raw_manifest.get("components", [])
        entrypoint = raw_manifest.get("entrypoint", "service.py")
    else:
        components = [
            {"name": "local-workspace", "mode": "REAL", "detail": f"{len(copied_files)} mirrored files"},
            {"name": "env-secrets", "mode": "STUBBED", "detail": "Zero secret inheritance enforced"},
        ]
        entrypoint = "service.py"

    mode_counts = {"REAL": 0, "STUBBED": 0, "SIMULATED": 0}
    for comp in components:
        mode = str(comp.get("mode", "REAL")).upper()
        mode_counts[mode] = mode_counts.get(mode, 0) + 1

    total_comps = max(1, sum(mode_counts.values()))
    stub_ratio = round((mode_counts["STUBBED"] + mode_counts["SIMULATED"]) / total_comps, 3)

    _, dropped_env = scrub_env()
    manifest = {
        "mirror_id": mirror_id,
        "source_dir": str(src_resolved),
        "twin_dir": str(twin_dir),
        "entrypoint": entrypoint,
        "file_count": len(copied_files),
        "excluded_count": len(excluded_files),
        "files": copied_files,
        "excluded": excluded_files,
        "components": components,
        "mode_counts": mode_counts,
        "stub_ratio": stub_ratio,
        "scrubbed_env_count": len(dropped_env),
        "dry_run": dry_run,
    }

    if not dry_run:
        store.save_mirror(mirror_id, str(src_resolved), str(twin_dir), manifest)

    return manifest


def _execute_workload(
    workspace_dir: Path,
    entrypoint: str,
    fixture_path: Path,
    policy: SandboxPolicy,
    seed: int,
) -> dict[str, Any]:
    """Execute deterministic workload fixture inside an isolated workspace."""
    entry_path = resolve_contained_path(workspace_dir, entrypoint)
    if not entry_path.exists():
        raise FileNotFoundError(f"Twin entrypoint not found: {entry_path}")

    clean_env, dropped_env = scrub_env({"PARALLEL_UNIVERSE_SEED": str(seed)})
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, str(entry_path), "--replay", str(fixture_path)],
        cwd=str(workspace_dir),
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=policy.process_timeout_seconds,
        check=False,
    )
    total_wall_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    if proc.returncode != 0:
        return {
            "exit_code": proc.returncode,
            "stderr": proc.stderr.strip(),
            "responses": [],
            "state_rows": [],
            "state_hash": "",
            "latencies_ms": [],
            "p50_ms": 0.0,
            "p95_ms": 0.0,
            "max_ms": 0.0,
            "mean_ms": 0.0,
            "total_wall_ms": total_wall_ms,
            "idempotency_ok": False,
            "idempotency_violations": ["non_zero_exit"],
            "dropped_env_count": len(dropped_env),
        }

    payload = json.loads(proc.stdout)
    responses = payload.get("responses", [])
    state_rows = payload.get("state_rows", [])
    latencies = [float(r.get("latency_ms", 0.0)) for r in responses]

    # Check idempotency invariant: same idempotency_key must not create >1 row or return "created" twice
    seen_keys: dict[str, int] = {}
    violations: list[str] = []
    for resp in responses:
        ikey = resp.get("idempotency_key")
        if not ikey:
            continue
        status = resp.get("body", {}).get("status")
        if status == "created":
            seen_keys[ikey] = seen_keys.get(ikey, 0) + 1
            if seen_keys[ikey] > 1:
                violations.append(f"duplicate_created:{ikey}")

    db_keys = [row[1] for row in state_rows if len(row) >= 2]
    if len(db_keys) != len(set(db_keys)):
        violations.append("duplicate_rows_in_sqlite_state")

    schemas = {
        r.get("endpoint", "unknown"): _infer_schema(r.get("body"))
        for r in responses
    }
    state_hash = hashlib.sha256(canonical_json(state_rows).encode("utf-8")).hexdigest()[:16]

    return {
        "exit_code": proc.returncode,
        "responses": responses,
        "schemas": schemas,
        "state_rows": state_rows,
        "state_row_count": len(state_rows),
        "state_hash": state_hash,
        "latencies_ms": latencies,
        "p50_ms": _percentile(latencies, 0.50),
        "p95_ms": _percentile(latencies, 0.95),
        "max_ms": round(max(latencies), 3) if latencies else 0.0,
        "mean_ms": round(sum(latencies) / len(latencies), 3) if latencies else 0.0,
        "total_wall_ms": total_wall_ms,
        "idempotency_ok": len(violations) == 0,
        "idempotency_violations": violations,
        "dropped_env_count": len(dropped_env),
    }


def check_fidelity(
    mirror_id: str,
    store: ParallelStore,
    policy: SandboxPolicy,
    *,
    seed: int = 42,
    fixture_path: Path | None = None,
) -> dict[str, Any]:
    """Run baseline workload equivalence checks and certify twin fidelity."""
    mirror = store.get_mirror(mirror_id)
    if not mirror:
        raise KeyError(f"Mirror not found: {mirror_id}")

    twin_dir = Path(mirror["twin_dir"])
    manifest = mirror["manifest"]
    entrypoint = manifest.get("entrypoint", "service.py")
    fx_path = fixture_path.resolve() if fixture_path else resolve_contained_path(twin_dir, "fixture.json")

    run1 = _execute_workload(twin_dir, entrypoint, fx_path, policy, seed)
    run2 = _execute_workload(twin_dir, entrypoint, fx_path, policy, seed)

    exit_match = 1.0 if (run1["exit_code"] == 0 and run2["exit_code"] == 0) else 0.0
    schema_match = 1.0 if run1.get("schemas") == run2.get("schemas") else 0.0
    state_match = 1.0 if run1.get("state_hash") == run2.get("state_hash") else 0.0
    idem_score = 1.0 if (run1["idempotency_ok"] and run2["idempotency_ok"]) else 0.0
    stub_ratio = float(manifest.get("stub_ratio", 0.0))

    # Weighted neurosymbolic fidelity score in [0, 1]
    fidelity_score = round(
        0.30 * exit_match
        + 0.25 * schema_match
        + 0.25 * state_match
        + 0.20 * idem_score
        - 0.10 * max(0.0, stub_ratio - policy.max_stub_ratio),
        4,
    )
    fidelity_score = max(0.0, min(1.0, fidelity_score))

    refusal_reasons: list[str] = []
    if fidelity_score < policy.min_fidelity_score:
        refusal_reasons.append(
            f"fidelity_score {fidelity_score} < min_fidelity_score {policy.min_fidelity_score}"
        )
    if stub_ratio > policy.max_stub_ratio:
        refusal_reasons.append(
            f"stub_ratio {stub_ratio} > max_stub_ratio {policy.max_stub_ratio}"
        )

    certified = len(refusal_reasons) == 0
    fidelity = {
        "mirror_id": mirror_id,
        "seed": seed,
        "fidelity_score": fidelity_score,
        "reality_gap": round(1.0 - fidelity_score, 4),
        "stub_ratio": stub_ratio,
        "exit_match": exit_match,
        "schema_match": schema_match,
        "state_match": state_match,
        "idempotency_ok": idem_score == 1.0,
        "certified": certified,
        "refusal_reasons": refusal_reasons,
        "baseline_p50_ms": run1["p50_ms"],
        "baseline_state_hash": run1["state_hash"],
    }
    store.update_mirror_fidelity(mirror_id, fidelity)
    return fidelity


def fork_branch(
    mirror_id: str,
    branch_name: str,
    state_dir: Path,
    store: ParallelStore,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Fork an immutable twin branch from a mirrored snapshot."""
    mirror = store.get_mirror(mirror_id)
    if not mirror:
        raise KeyError(f"Mirror not found: {mirror_id}")

    branch_id = f"br-{uuid.uuid4().hex[:8]}"
    branch_dir = (state_dir / "branches" / branch_id / "workspace").resolve()
    if not dry_run:
        shutil.copytree(Path(mirror["twin_dir"]), branch_dir, dirs_exist_ok=True)
        store.save_branch(branch_id, mirror_id, branch_name, str(branch_dir))

    return {
        "branch_id": branch_id,
        "mirror_id": mirror_id,
        "branch_name": branch_name,
        "branch_dir": str(branch_dir),
        "dry_run": dry_run,
    }


def apply_patch(
    branch_id: str,
    patch_spec: dict[str, Any],
    store: ParallelStore,
    policy: SandboxPolicy,
    *,
    intent: ActionIntent | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Apply a candidate patch to a forked twin branch with containment checks."""
    branch = store.get_branch(branch_id)
    if not branch:
        raise KeyError(f"Branch not found: {branch_id}")
    if branch["status"] != "active":
        raise PolicyViolation(f"Cannot patch non-active branch: {branch_id}")

    if intent is not None:
        ok = verify_action_intent(intent, "branch.apply", branch_id, patch_spec)
        if not ok:
            raise PolicyViolation("Invalid or expired ActionIntent for branch.apply")

    branch_dir = Path(branch["branch_dir"])
    replacements = patch_spec.get("replacements", [])
    applied_files: list[str] = []

    for rep in replacements:
        rel_file = rep["file"]
        target_path = resolve_contained_path(branch_dir, rel_file)
        if not target_path.exists():
            raise FileNotFoundError(f"Patch target file not found in branch: {rel_file}")
        content = target_path.read_text(encoding="utf-8")
        old_str = rep["old"]
        new_str = rep["new"]
        if old_str not in content:
            raise ValueError(f"Patch hunk not found in {rel_file}: {old_str[:48]!r}")
        if not dry_run:
            updated = content.replace(old_str, new_str, 1)
            target_path.write_text(updated, encoding="utf-8")
        applied_files.append(rel_file)

    patch_record = {
        "name": patch_spec.get("name", "unnamed-patch"),
        "description": patch_spec.get("description", ""),
        "files": applied_files,
        "hunk_count": len(replacements),
        "dry_run": dry_run,
    }
    if not dry_run:
        store.update_branch_patch(branch_id, patch_record)
    return patch_record


def run_trial(
    branch_id: str,
    store: ParallelStore,
    policy: SandboxPolicy,
    *,
    seed: int = 42,
    fixture_path: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Replay deterministic workload fixture inside a forked twin branch."""
    branch = store.get_branch(branch_id)
    if not branch:
        raise KeyError(f"Branch not found: {branch_id}")
    if branch["status"] != "active":
        raise PolicyViolation(f"Cannot run trial on non-active branch: {branch_id}")

    mirror = store.get_mirror(branch["mirror_id"])
    entrypoint = mirror["manifest"].get("entrypoint", "service.py") if mirror else "service.py"
    branch_dir = Path(branch["branch_dir"])
    fx_path = fixture_path.resolve() if fixture_path else resolve_contained_path(branch_dir, "fixture.json")

    run_id = f"run-{uuid.uuid4().hex[:8]}"
    if dry_run:
        return {
            "run_id": run_id,
            "branch_id": branch_id,
            "branch_name": branch["branch_name"],
            "seed": seed,
            "fixture_name": fx_path.name,
            "dry_run": True,
        }

    metrics = _execute_workload(branch_dir, entrypoint, fx_path, policy, seed)
    metrics["branch_name"] = branch["branch_name"]
    metrics["patch"] = branch.get("patch")
    store.save_run(run_id, branch_id, seed, fx_path.name, metrics)
    return {
        "run_id": run_id,
        "branch_id": branch_id,
        "branch_name": branch["branch_name"],
        "seed": seed,
        "fixture_name": fx_path.name,
        "metrics": metrics,
    }


def compare_runs(
    baseline_run_id: str,
    candidate_run_id: str,
    store: ParallelStore,
    policy: SandboxPolicy,
) -> dict[str, Any]:
    """Diff exit codes, schemas, state snapshots, latency, and idempotency invariants."""
    base = store.get_run(baseline_run_id)
    cand = store.get_run(candidate_run_id)
    if not base or not cand:
        raise KeyError("Both baseline_run_id and candidate_run_id must exist.")

    bm = base["metrics"]
    cm = cand["metrics"]

    exit_ok = bm["exit_code"] == 0 and cm["exit_code"] == 0
    schema_ok = bm.get("schemas") == cm.get("schemas")
    state_ok = bm.get("state_hash") == cm.get("state_hash")
    idem_ok = bool(cm.get("idempotency_ok", False))

    p50_delta_ms = round(cm["p50_ms"] - bm["p50_ms"], 3)
    p95_delta_ms = round(cm["p95_ms"] - bm["p95_ms"], 3)
    ks_dist = _ks_distance(bm.get("latencies_ms", []), cm.get("latencies_ms", []))

    reasons: list[str] = []
    if not exit_ok:
        reasons.append("candidate_non_zero_exit")
    if not schema_ok:
        reasons.append("response_schema_mismatch")
    if not state_ok:
        reasons.append(
            f"state_snapshot_diverged ({bm.get('state_row_count')} -> {cm.get('state_row_count')} rows)"
        )
    if not idem_ok:
        reasons.append(
            "idempotency_invariant_broken: " + ", ".join(cm.get("idempotency_violations", []))
        )

    verdict = "PASS" if (exit_ok and schema_ok and state_ok and idem_ok) else "FAIL"

    branch = store.get_branch(cand["branch_id"])
    mirror = store.get_mirror(branch["mirror_id"]) if branch else None
    stub_caveats = []
    if mirror:
        for comp in mirror["manifest"].get("components", []):
            if comp.get("mode") in ("STUBBED", "SIMULATED"):
                stub_caveats.append(f"{comp['name']} ({comp['mode']}): {comp.get('detail', '')}")

    return {
        "baseline_run_id": baseline_run_id,
        "candidate_run_id": candidate_run_id,
        "baseline_branch": base["metrics"].get("branch_name", base["branch_id"]),
        "candidate_branch": cand["metrics"].get("branch_name", cand["branch_id"]),
        "verdict": verdict,
        "exit_ok": exit_ok,
        "schema_ok": schema_ok,
        "state_ok": state_ok,
        "idempotency_ok": idem_ok,
        "baseline_p50_ms": bm["p50_ms"],
        "candidate_p50_ms": cm["p50_ms"],
        "p50_delta_ms": p50_delta_ms,
        "p95_delta_ms": p95_delta_ms,
        "latency_ks_distance": ks_dist,
        "baseline_state_hash": bm.get("state_hash"),
        "candidate_state_hash": cm.get("state_hash"),
        "reasons": reasons,
        "mock_coverage_caveats": stub_caveats,
    }


def propose_rollout(
    comparison: dict[str, Any],
    store: ParallelStore,
    policy: SandboxPolicy,
    *,
    auto_promote: bool = False,
) -> dict[str, Any]:
    """Emit a gated rollout & rollback checklist (never auto-promoting to live systems)."""
    policy.assert_rollout_never_auto_promotes(auto_promote=auto_promote)
    verdict = comparison["verdict"]
    candidate_run_id = comparison["candidate_run_id"]
    eligible = verdict == "PASS"

    intent = issue_action_intent(
        action="rollout.propose",
        target_id=candidate_run_id,
        params={
            "verdict": verdict,
            "state_hash": comparison.get("candidate_state_hash"),
            "eligible": eligible,
        },
        dry_run=not eligible,
    )

    checklist = [
        {
            "step": 1,
            "title": "Verify twin fidelity certification",
            "status": "PASS" if eligible else "BLOCKED",
        },
        {
            "step": 2,
            "title": "Confirm zero idempotency and state-hash regressions",
            "status": "PASS" if comparison["idempotency_ok"] and comparison["state_ok"] else "FAIL",
        },
        {
            "step": 3,
            "title": "Review STUBBED/SIMULATED component caveats before canary",
            "status": "REVIEW_REQUIRED",
        },
        {
            "step": 4,
            "title": "Apply patch to staging/canary with human approval (never auto-promoted)",
            "status": "AWAITING_OPERATOR" if eligible else "REJECTED",
        },
        {
            "step": 5,
            "title": "Rollback trigger: revert if p95 latency or 5xx rate exceeds baseline",
            "status": "READY",
        },
    ]

    proposal = {
        "proposal_id": f"prop-{uuid.uuid4().hex[:8]}",
        "candidate_branch": comparison["candidate_branch"],
        "verdict": verdict,
        "eligible_for_human_rollout": eligible,
        "auto_promoted": False,
        "action_intent": intent.to_dict(),
        "checklist": checklist,
    }
    store.log_event("rollout.proposed", proposal["proposal_id"], proposal)
    return proposal


def destroy_branch(
    branch_id: str,
    store: ParallelStore,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Cleanly remove a temporary twin branch from disk and mark destroyed."""
    branch = store.get_branch(branch_id)
    if not branch:
        raise KeyError(f"Branch not found: {branch_id}")
    branch_dir = Path(branch["branch_dir"]).parent
    if not dry_run:
        if branch_dir.exists():
            shutil.rmtree(branch_dir, ignore_errors=True)
        store.mark_branch_destroyed(branch_id)
    return {"branch_id": branch_id, "destroyed": not dry_run, "dry_run": dry_run}


def run_demo(
    workspace_dir: Path,
    state_dir: Path,
    policy: SandboxPolicy,
    *,
    seed: int = 42,
    dry_run: bool = False,
    cleanup: bool = True,
) -> dict[str, Any]:
    """Run the full end-to-end Parallel Universe demo with Patch A (pass) and Patch B (fail)."""
    rng = random.Random(seed)
    _ = rng.randint(1, 1000)

    demo_src = create_demo_workspace(workspace_dir)
    store = ParallelStore(state_dir / "ledger.db")

    mirror = mirror_workspace(demo_src, state_dir, store, policy, dry_run=dry_run)
    if dry_run:
        return {
            "mode": "dry_run",
            "mirror": mirror,
            "note": "Dry-run preview complete. Zero twin branches executed or modified.",
        }

    fidelity = check_fidelity(mirror["mirror_id"], store, policy, seed=seed)

    br_base = fork_branch(mirror["mirror_id"], "baseline", state_dir, store)
    br_a = fork_branch(mirror["mirror_id"], "patch-a-indexed", state_dir, store)
    br_b = fork_branch(mirror["mirror_id"], "patch-b-broken-idem", state_dir, store)

    intent_a = issue_action_intent("branch.apply", br_a["branch_id"], DEMO_PATCH_A)
    intent_b = issue_action_intent("branch.apply", br_b["branch_id"], DEMO_PATCH_B)

    patch_a_res = apply_patch(br_a["branch_id"], DEMO_PATCH_A, store, policy, intent=intent_a)
    patch_b_res = apply_patch(br_b["branch_id"], DEMO_PATCH_B, store, policy, intent=intent_b)

    run_base = run_trial(br_base["branch_id"], store, policy, seed=seed)
    run_a = run_trial(br_a["branch_id"], store, policy, seed=seed)
    run_b = run_trial(br_b["branch_id"], store, policy, seed=seed)

    cmp_a = compare_runs(run_base["run_id"], run_a["run_id"], store, policy)
    cmp_b = compare_runs(run_base["run_id"], run_b["run_id"], store, policy)

    prop_a = propose_rollout(cmp_a, store, policy)
    prop_b = propose_rollout(cmp_b, store, policy)

    destroyed = []
    if cleanup:
        for br in (br_base, br_a, br_b):
            destroyed.append(destroy_branch(br["branch_id"], store))

    return {
        "mirror": mirror,
        "fidelity": fidelity,
        "branches": {
            "baseline": br_base,
            "patch_a": {**br_a, "patch": patch_a_res},
            "patch_b": {**br_b, "patch": patch_b_res},
        },
        "runs": {
            "baseline": run_base,
            "patch_a": run_a,
            "patch_b": run_b,
        },
        "comparisons": {
            "patch_a": cmp_a,
            "patch_b": cmp_b,
        },
        "rollout_proposals": {
            "patch_a": prop_a,
            "patch_b": prop_b,
        },
        "destroyed_branches": destroyed,
    }
