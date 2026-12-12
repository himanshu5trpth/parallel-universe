"""Unit and integration tests for Parallel Universe."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from parallel_universe.cli import main as cli_main
from parallel_universe.engine import (
    DEMO_PATCH_A,
    DEMO_PATCH_B,
    apply_patch,
    check_fidelity,
    compare_runs,
    create_demo_workspace,
    destroy_branch,
    fork_branch,
    mirror_workspace,
    propose_rollout,
    run_demo,
    run_trial,
)
from parallel_universe.mcp_server import handle_jsonrpc_message
from parallel_universe.policy import (
    PolicyViolation,
    SandboxPolicy,
    issue_action_intent,
    resolve_contained_path,
    scrub_env,
    verify_action_intent,
)
from parallel_universe.reports import render_output
from parallel_universe.storage import ParallelStore


class TestPolicy(unittest.TestCase):
    def test_action_intent_roundtrip_and_tamper(self) -> None:
        params = {"patch": "a", "count": 2}
        intent = issue_action_intent("branch.apply", "br-1234", params, ttl_seconds=60.0)
        self.assertTrue(verify_action_intent(intent, "branch.apply", "br-1234", params))
        self.assertFalse(verify_action_intent(intent, "branch.apply", "br-9999", params))
        self.assertFalse(verify_action_intent(intent, "branch.apply", "br-1234", {"patch": "b"}))
        self.assertFalse(
            verify_action_intent(intent, "branch.apply", "br-1234", params, now=intent.expires_at + 10.0)
        )

    def test_path_containment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ok = resolve_contained_path(root, "sub/file.py")
            self.assertTrue(str(ok).startswith(str(root.resolve())))
            with self.assertRaises(PolicyViolation):
                resolve_contained_path(root, "../../etc/passwd")

    def test_scrub_env_drops_secrets(self) -> None:
        old = os.environ.get("MY_SECRET_TOKEN")
        os.environ["MY_SECRET_TOKEN"] = "topsecret"
        try:
            clean, dropped = scrub_env()
            self.assertNotIn("MY_SECRET_TOKEN", clean)
            self.assertIn("MY_SECRET_TOKEN", dropped)
            with self.assertRaises(PolicyViolation):
                scrub_env({"API_KEY": "nope"})
        finally:
            if old is None:
                os.environ.pop("MY_SECRET_TOKEN", None)
            else:
                os.environ["MY_SECRET_TOKEN"] = old

    def test_auto_promotion_blocked(self) -> None:
        policy = SandboxPolicy()
        with self.assertRaises(PolicyViolation):
            policy.assert_rollout_never_auto_promotes(auto_promote=True)


class TestEngineAndStorage(unittest.TestCase):
    def test_mirror_excludes_secret_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = create_demo_workspace(root / "src")
            (src / ".env").write_text("SECRET_KEY=12345\n", encoding="utf-8")
            (src / "private.pem").write_text("PRIVATE\n", encoding="utf-8")

            state = root / "state"
            store = ParallelStore(state / "ledger.db")
            manifest = mirror_workspace(src, state, store, SandboxPolicy())

            copied_paths = {f["path"] for f in manifest["files"]}
            excluded_paths = {f["path"] for f in manifest["excluded"]}
            self.assertIn("service.py", copied_paths)
            self.assertIn(".env", excluded_paths)
            self.assertIn("private.pem", excluded_paths)
            self.assertFalse((Path(manifest["twin_dir"]) / ".env").exists())

    def test_fidelity_refusal_on_high_stub_ratio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = create_demo_workspace(root / "src")
            state = root / "state"
            store = ParallelStore(state / "ledger.db")
            strict_policy = SandboxPolicy(max_stub_ratio=0.10)
            manifest = mirror_workspace(src, state, store, strict_policy)
            fid = check_fidelity(manifest["mirror_id"], store, strict_policy, seed=42)
            self.assertFalse(fid["certified"])
            self.assertTrue(any("stub_ratio" in r for r in fid["refusal_reasons"]))

    def test_full_demo_patch_a_passes_patch_b_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            res = run_demo(root / "src", root / "state", SandboxPolicy(), seed=42, cleanup=True)
            self.assertTrue(res["fidelity"]["certified"])
            self.assertEqual(res["comparisons"]["patch_a"]["verdict"], "PASS")
            self.assertEqual(res["comparisons"]["patch_b"]["verdict"], "FAIL")
            self.assertTrue(res["comparisons"]["patch_b"]["idempotency_ok"] is False)
            self.assertFalse(res["rollout_proposals"]["patch_a"]["auto_promoted"])
            self.assertFalse(res["rollout_proposals"]["patch_b"]["eligible_for_human_rollout"])
            self.assertEqual(len(res["destroyed_branches"]), 3)

    def test_jsonld_export_and_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            res = run_demo(root / "src", root / "state", SandboxPolicy(), seed=7, cleanup=True)
            store = ParallelStore(root / "state" / "ledger.db")
            doc = store.export_jsonld()
            self.assertEqual(doc["@type"], "LedgerExport")
            self.assertIn("@context", doc)

            for fmt in ("text", "json", "jsonld", "markdown", "html"):
                out = render_output(res, fmt, no_color=True)
                self.assertTrue(len(out) > 50)
                if fmt == "html":
                    self.assertIn("Side-by-Side Twin Fidelity", out)


class TestCLIAndMCP(unittest.TestCase):
    def test_cli_doctor_and_demo_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_html = Path(tmp) / "dossier.html"
            rc1 = cli_main(["--no-color", "--quiet", "doctor"])
            self.assertEqual(rc1, 0)
            rc2 = cli_main(["--dry-run", "--quiet", "demo"])
            self.assertEqual(rc2, 0)
            rc3 = cli_main(["--format", "html", "--output", str(out_html), "--quiet", "demo"])
            self.assertEqual(rc3, 0)
            self.assertTrue(out_html.exists())
            self.assertIn("Parallel Universe", out_html.read_text(encoding="utf-8"))

    def test_mcp_jsonrpc_lifecycle(self) -> None:
        init_resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "parallel-universe")

        list_resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tool_names = {t["name"] for t in list_resp["result"]["tools"]}
        self.assertIn("parallel_demo", tool_names)
        self.assertIn("parallel_mirror", tool_names)

        call_resp = handle_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "parallel_doctor", "arguments": {}},
            }
        )
        self.assertFalse(call_resp["result"]["isError"])
        payload = json.loads(call_resp["result"]["content"][0]["text"])
        self.assertEqual(payload["status"], "healthy")


if __name__ == "__main__":
    unittest.main()
