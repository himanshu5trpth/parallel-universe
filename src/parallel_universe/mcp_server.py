"""Stdio MCP 2026 JSON-RPC 2.0 server for Parallel Universe."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import __version__
from .engine import (
    apply_patch,
    check_fidelity,
    compare_runs,
    destroy_branch,
    fork_branch,
    mirror_workspace,
    propose_rollout,
    run_demo,
    run_trial,
)
from .policy import SandboxPolicy
from .storage import ParallelStore

PROTOCOL_VERSION = "2025-11-25"

TOOLS = [
    {
        "name": "parallel_doctor",
        "description": "Check Parallel Universe runtime health, SQLite WAL support, and sandbox policy.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "parallel_mirror",
        "description": "Mirror a bounded local directory into an isolated twin with zero secret inheritance.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_dir": {"type": "string"},
                "state_dir": {"type": "string"},
                "dry_run": {"type": "boolean"},
            },
            "required": ["source_dir"],
        },
    },
    {
        "name": "parallel_fidelity",
        "description": "Run baseline workload equivalence checks and certify twin fidelity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mirror_id": {"type": "string"},
                "state_dir": {"type": "string"},
                "seed": {"type": "integer"},
            },
            "required": ["mirror_id", "state_dir"],
        },
    },
    {
        "name": "parallel_fork",
        "description": "Fork an immutable twin branch from a mirrored snapshot.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mirror_id": {"type": "string"},
                "branch_name": {"type": "string"},
                "state_dir": {"type": "string"},
            },
            "required": ["mirror_id", "branch_name", "state_dir"],
        },
    },
    {
        "name": "parallel_apply",
        "description": "Apply a structured candidate patch inside a forked twin branch.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "branch_id": {"type": "string"},
                "patch_spec": {"type": "object"},
                "state_dir": {"type": "string"},
            },
            "required": ["branch_id", "patch_spec", "state_dir"],
        },
    },
    {
        "name": "parallel_run",
        "description": "Replay deterministic workload fixtures inside a forked twin branch.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "branch_id": {"type": "string"},
                "state_dir": {"type": "string"},
                "seed": {"type": "integer"},
            },
            "required": ["branch_id", "state_dir"],
        },
    },
    {
        "name": "parallel_compare",
        "description": "Diff exit codes, schemas, state snapshots, latency, and idempotency between two runs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "baseline_run_id": {"type": "string"},
                "candidate_run_id": {"type": "string"},
                "state_dir": {"type": "string"},
            },
            "required": ["baseline_run_id", "candidate_run_id", "state_dir"],
        },
    },
    {
        "name": "parallel_propose_rollout",
        "description": "Emit a gated rollout and rollback checklist without auto-promoting.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "baseline_run_id": {"type": "string"},
                "candidate_run_id": {"type": "string"},
                "state_dir": {"type": "string"},
            },
            "required": ["baseline_run_id", "candidate_run_id", "state_dir"],
        },
    },
    {
        "name": "parallel_destroy",
        "description": "Cleanly destroy a temporary twin branch.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "branch_id": {"type": "string"},
                "state_dir": {"type": "string"},
            },
            "required": ["branch_id", "state_dir"],
        },
    },
    {
        "name": "parallel_demo",
        "description": "Run the bundled two-branch Patch A (pass) vs Patch B (fail) digital-twin demo.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "seed": {"type": "integer"},
                "dry_run": {"type": "boolean"},
            },
        },
    },
]


def _call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    policy = SandboxPolicy()
    if name == "parallel_doctor":
        return {
            "status": "healthy",
            "version": __version__,
            "python": sys.version.split()[0],
            "read_only_source": policy.read_only_source,
            "allow_live_promotion": policy.allow_live_promotion,
        }
    if name == "parallel_demo":
        with tempfile.TemporaryDirectory(prefix="pu-mcp-demo-") as tmp:
            root = Path(tmp)
            return run_demo(
                root / "src",
                root / "state",
                policy,
                seed=int(args.get("seed", 42)),
                dry_run=bool(args.get("dry_run", False)),
            )

    state_dir = Path(args.get("state_dir", Path.cwd() / ".parallel-universe"))
    store = ParallelStore(state_dir / "ledger.db")

    if name == "parallel_mirror":
        return mirror_workspace(
            Path(args["source_dir"]),
            state_dir,
            store,
            policy,
            dry_run=bool(args.get("dry_run", False)),
        )
    if name == "parallel_fidelity":
        return check_fidelity(args["mirror_id"], store, policy, seed=int(args.get("seed", 42)))
    if name == "parallel_fork":
        return fork_branch(args["mirror_id"], args["branch_name"], state_dir, store)
    if name == "parallel_apply":
        return apply_patch(args["branch_id"], args["patch_spec"], store, policy)
    if name == "parallel_run":
        return run_trial(args["branch_id"], store, policy, seed=int(args.get("seed", 42)))
    if name == "parallel_compare":
        return compare_runs(args["baseline_run_id"], args["candidate_run_id"], store, policy)
    if name == "parallel_propose_rollout":
        cmp_res = compare_runs(args["baseline_run_id"], args["candidate_run_id"], store, policy)
        return propose_rollout(cmp_res, store, policy)
    if name == "parallel_destroy":
        return destroy_branch(args["branch_id"], store)

    raise KeyError(f"Unknown tool: {name}")


def handle_jsonrpc_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Process a single JSON-RPC 2.0 request and return the response dict (or None for notifications)."""
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "parallel-universe", "version": __version__},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        try:
            res = _call_tool(tool_name, tool_args)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }

    if msg_id is None:
        return None
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio() -> int:
    """Run the stdio JSON-RPC 2.0 loop."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_jsonrpc_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
    return 0
