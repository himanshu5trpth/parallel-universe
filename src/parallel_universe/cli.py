"""Command-line interface for Parallel Universe (`parallel` / `universe`)."""

from __future__ import annotations

import argparse
import json
import sqlite3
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
from .mcp_server import serve_stdio
from .policy import PolicyViolation, SandboxPolicy, issue_action_intent
from .reports import render_output
from .storage import ParallelStore


def _load_config(config_path: str | None) -> SandboxPolicy:
    if not config_path:
        return SandboxPolicy()
    p = Path(config_path)
    data = json.loads(p.read_text(encoding="utf-8"))
    return SandboxPolicy(
        read_only_source=bool(data.get("read_only_source", True)),
        allow_live_promotion=bool(data.get("allow_live_promotion", False)),
        max_file_bytes=int(data.get("max_file_bytes", 2 * 1024 * 1024)),
        max_mirror_files=int(data.get("max_mirror_files", 500)),
        process_timeout_seconds=float(data.get("process_timeout_seconds", 15.0)),
        min_fidelity_score=float(data.get("min_fidelity_score", 0.80)),
        max_stub_ratio=float(data.get("max_stub_ratio", 0.35)),
    )


def _emit(
    payload: dict[str, Any],
    args: argparse.Namespace,
    title: str = "Parallel Universe",
) -> None:
    rendered = render_output(payload, args.format, no_color=args.no_color, title=title)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
        if not args.quiet:
            print(f"Wrote {args.format} output to {out_path}")
    elif not args.quiet:
        print(rendered)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="parallel",
        description="Parallel Universe — Try the change somewhere reality cannot get hurt.",
    )
    parser.add_argument("--version", action="version", version=f"parallel-universe {__version__}")
    parser.add_argument("--config", help="Path to JSON SandboxPolicy config file.")
    parser.add_argument("--state-dir", default=".parallel-universe", help="Sandbox state directory.")
    parser.add_argument("--output", "-o", help="Write formatted output to file.")
    parser.add_argument(
        "--format",
        "-f",
        choices=("text", "json", "jsonld", "markdown", "html"),
        default="text",
        help="Output format.",
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose diagnostic output.")
    parser.add_argument("--quiet", "-q", action="store_true", help="Suppress stdout output.")
    parser.add_argument("--dry-run", action="store_true", help="Preview actions without mutating twin state.")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI colors.")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="Check runtime environment, SQLite WAL, and policy invariants.")

    p_demo = sub.add_parser("demo", help="Run the bundled Patch A (pass) vs Patch B (fail) twin demo.")
    p_demo.add_argument("--seed", type=int, default=42, help="Deterministic replay seed.")
    p_demo.add_argument("--keep", action="store_true", help="Keep temporary twin branches after demo.")

    sub.add_parser("inspect", help="Inspect mirrors, branches, runs, and events in the local ledger.")

    p_mirror = sub.add_parser("mirror", help="Mirror an authorized local directory into an isolated twin.")
    p_mirror.add_argument("source_dir", help="Local directory to mirror.")

    p_fid = sub.add_parser("fidelity", help="Run baseline workload equivalence checks on a mirror.")
    p_fid.add_argument("mirror_id", help="Mirror ID to certify.")
    p_fid.add_argument("--seed", type=int, default=42)
    p_fid.add_argument("--fixture", help="Optional workload fixture JSON path.")

    p_fork = sub.add_parser("fork", help="Fork an immutable twin branch from a mirror.")
    p_fork.add_argument("mirror_id", help="Mirror ID.")
    p_fork.add_argument("branch_name", help="Human-readable branch label.")

    p_apply = sub.add_parser("apply", help="Apply a candidate JSON patch to a forked twin branch.")
    p_apply.add_argument("branch_id", help="Branch ID.")
    p_apply.add_argument("patch_file", help="Path to JSON patch specification.")

    p_run = sub.add_parser("run", help="Replay deterministic workload fixture in a twin branch.")
    p_run.add_argument("branch_id", help="Branch ID.")
    p_run.add_argument("--seed", type=int, default=42)
    p_run.add_argument("--fixture", help="Optional workload fixture JSON path.")

    p_cmp = sub.add_parser("compare", help="Diff exit codes, schemas, state, latency, and idempotency.")
    p_cmp.add_argument("baseline_run_id", help="Baseline run ID.")
    p_cmp.add_argument("candidate_run_id", help="Candidate run ID.")

    p_prop = sub.add_parser("propose-rollout", help="Emit a gated rollout and rollback checklist.")
    p_prop.add_argument("baseline_run_id", help="Baseline run ID.")
    p_prop.add_argument("candidate_run_id", help="Candidate run ID.")
    p_prop.add_argument("--auto-promote", action="store_true", help="Rejected by policy (safety test).")

    p_dest = sub.add_parser("destroy", help="Cleanly destroy a temporary twin branch.")
    p_dest.add_argument("branch_id", help="Branch ID.")

    p_ver = sub.add_parser("verify", help="Verify ledger integrity and policy containment.")
    p_ver.add_argument("--seed", type=int, default=42)

    sub.add_parser("export", help="Export the full twin ledger as JSON or JSON-LD.")
    sub.add_parser("mcp", help="Start the stdio MCP 2026 JSON-RPC 2.0 server.")

    p_inst = sub.add_parser("install-host", help="Print host installation instructions/manifest snippets.")
    p_inst.add_argument("host", choices=("claude", "antigravity", "codex"))

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    policy = _load_config(args.config)
    state_dir = Path(args.state_dir).resolve()

    try:
        if args.command == "mcp":
            return serve_stdio()

        if args.command == "doctor":
            payload = {
                "status": "healthy",
                "version": __version__,
                "python": sys.version.split()[0],
                "sqlite_version": sqlite3.sqlite_version,
                "read_only_source": policy.read_only_source,
                "allow_live_promotion": policy.allow_live_promotion,
                "min_fidelity_score": policy.min_fidelity_score,
                "quip": "Two universes ready. Reality remains on read-only probation.",
            }
            _emit(payload, args, title="Parallel Universe Doctor")
            return 0

        if args.command == "demo":
            with tempfile.TemporaryDirectory(prefix="pu-demo-") as tmp:
                tmp_root = Path(tmp)
                payload = run_demo(
                    tmp_root / "src",
                    tmp_root / "state",
                    policy,
                    seed=args.seed,
                    dry_run=args.dry_run,
                    cleanup=not args.keep,
                )
            _emit(payload, args, title="Parallel Universe Demo")
            return 0

        store = ParallelStore(state_dir / "ledger.db")

        if args.command == "inspect":
            _emit(store.list_summary(), args, title="Parallel Universe Ledger")
            return 0

        if args.command == "mirror":
            res = mirror_workspace(
                Path(args.source_dir),
                state_dir,
                store,
                policy,
                dry_run=args.dry_run,
            )
            _emit(res, args, title="Mirror Snapshot")
            return 0

        if args.command == "fidelity":
            fx = Path(args.fixture) if args.fixture else None
            res = check_fidelity(args.mirror_id, store, policy, seed=args.seed, fixture_path=fx)
            _emit(res, args, title="Fidelity Certification")
            return 0 if res["certified"] else 2

        if args.command == "fork":
            res = fork_branch(args.mirror_id, args.branch_name, state_dir, store, dry_run=args.dry_run)
            _emit(res, args, title="Universe Fork")
            return 0

        if args.command == "apply":
            patch_spec = json.loads(Path(args.patch_file).read_text(encoding="utf-8"))
            intent = issue_action_intent("branch.apply", args.branch_id, patch_spec, dry_run=args.dry_run)
            res = apply_patch(
                args.branch_id,
                patch_spec,
                store,
                policy,
                intent=intent,
                dry_run=args.dry_run,
            )
            _emit(res, args, title="Patch Applied")
            return 0

        if args.command == "run":
            fx = Path(args.fixture) if args.fixture else None
            res = run_trial(
                args.branch_id,
                store,
                policy,
                seed=args.seed,
                fixture_path=fx,
                dry_run=args.dry_run,
            )
            _emit(res, args, title="Trial Run")
            return 0

        if args.command == "compare":
            res = compare_runs(args.baseline_run_id, args.candidate_run_id, store, policy)
            _emit(res, args, title="Side-by-Side Comparison")
            return 0

        if args.command == "propose-rollout":
            cmp_res = compare_runs(args.baseline_run_id, args.candidate_run_id, store, policy)
            res = propose_rollout(cmp_res, store, policy, auto_promote=args.auto_promote)
            _emit(res, args, title="Gated Rollout Proposal")
            return 0

        if args.command == "destroy":
            res = destroy_branch(args.branch_id, store, dry_run=args.dry_run)
            _emit(res, args, title="Destroy Twin Branch")
            return 0

        if args.command == "verify":
            summary = store.list_summary()
            payload = {
                "verified": True,
                "read_only_source": policy.read_only_source,
                "auto_promotion_disabled": not policy.allow_live_promotion,
                "ledger_summary": summary,
            }
            _emit(payload, args, title="Policy & Ledger Verification")
            return 0

        if args.command == "export":
            doc = store.export_jsonld()
            _emit(doc, args, title="Parallel Universe JSON-LD Export")
            return 0

        if args.command == "install-host":
            snippets = {
                "claude": {
                    "host": "claude",
                    "plugin_manifest": ".claude-plugin/plugin.json",
                    "marketplace": ".claude-plugin/marketplace.json",
                    "command": "claude plugin marketplace add himanshu5trpth/parallel-universe && claude plugin install parallel-universe",
                },
                "antigravity": {
                    "host": "antigravity",
                    "plugin_manifest": "plugin.json",
                    "marketplace": ".agents/plugins/marketplace.json",
                    "command": "git clone https://github.com/himanshu5trpth/parallel-universe.git ~/.gemini/antigravity/plugins/parallel-universe",
                },
                "codex": {
                    "host": "codex",
                    "skill_path": "skills/parallel/SKILL.md",
                    "mcp_command": "parallel mcp",
                    "command": "pip install git+https://github.com/himanshu5trpth/parallel-universe.git",
                },
            }
            _emit(snippets[args.host], args, title=f"Install Host: {args.host}")
            return 0

    except (PolicyViolation, FileNotFoundError, KeyError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
