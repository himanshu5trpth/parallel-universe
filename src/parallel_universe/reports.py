"""Output formatters: Terminal, JSON, JSON-LD, Markdown, and Dark-Mode HTML Dossier."""

from __future__ import annotations

import html
import json
from typing import Any

from .storage import JSONLD_CONTEXT


def _ansi(code: str, text: str, no_color: bool) -> str:
    if no_color:
        return text
    return f"\033[{code}m{text}\033[0m"


def format_text(data: dict[str, Any], *, no_color: bool = False, title: str = "Parallel Universe") -> str:
    """Format an engine or CLI payload as a quirky, readable terminal report."""
    lines: list[str] = []
    header = f"=== {title} :: Twin Sandbox Ledger ==="
    lines.append(_ansi("1;36", header, no_color))

    if "comparisons" in data and "fidelity" in data:
        fid = data["fidelity"]
        cert_tag = _ansi("1;32", "CERTIFIED", no_color) if fid["certified"] else _ansi("1;31", "REFUSED", no_color)
        lines.append(
            f"Mirror {fid['mirror_id']} | Fidelity: {fid['fidelity_score']:.3f} "
            f"(Reality Gap: {fid['reality_gap']:.3f}, Stub Ratio: {fid['stub_ratio']:.2f}) [{cert_tag}]"
        )
        lines.append("")
        for key in ("patch_a", "patch_b"):
            cmp_res = data["comparisons"][key]
            verdict = cmp_res["verdict"]
            v_str = _ansi("1;32", "PASS", no_color) if verdict == "PASS" else _ansi("1;31", "FAIL", no_color)
            lines.append(f"Branch: {cmp_res['candidate_branch']} -> Verdict: [{v_str}]")
            lines.append(
                f"  Latency p50: {cmp_res['baseline_p50_ms']:.3f} ms -> {cmp_res['candidate_p50_ms']:.3f} ms "
                f"(delta {cmp_res['p50_delta_ms']:+.3f} ms, KS={cmp_res['latency_ks_distance']:.3f})"
            )
            lines.append(
                f"  Invariants: exit={cmp_res['exit_ok']} schema={cmp_res['schema_ok']} "
                f"state={cmp_res['state_ok']} idempotency={cmp_res['idempotency_ok']}"
            )
            if cmp_res["reasons"]:
                lines.append("  Reasons: " + "; ".join(cmp_res["reasons"]))
            prop = data["rollout_proposals"][key]
            lines.append(
                f"  Return Ticket: {prop['proposal_id']} | eligible={prop['eligible_for_human_rollout']} "
                f"| auto_promoted={prop['auto_promoted']}"
            )
            lines.append("")
        lines.append(
            _ansi(
                "2",
                "Reality remained blissfully untouched. All temporary twin branches were cleaned up.",
                no_color,
            )
        )
        return "\n".join(lines)

    return json.dumps(data, indent=2, default=str)


def format_json(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, default=str)


def format_jsonld(data: dict[str, Any]) -> str:
    doc = {
        "@context": JSONLD_CONTEXT,
        "@type": "TwinReport",
        "payload": data,
    }
    return json.dumps(doc, indent=2, default=str)


def format_markdown(data: dict[str, Any], title: str = "Parallel Universe Report") -> str:
    lines = [f"# {title}", ""]
    if "fidelity" in data and "comparisons" in data:
        fid = data["fidelity"]
        lines.extend(
            [
                "## Mirror & Baseline Fidelity",
                f"- **Mirror ID**: `{fid['mirror_id']}`",
                f"- **Fidelity Score**: `{fid['fidelity_score']}` (Reality Gap: `{fid['reality_gap']}`)",
                f"- **Certified**: `{fid['certified']}`",
                "",
                "## Side-by-Side Branch Comparison",
                "| Branch | Verdict | p50 Delta (ms) | State Match | Idempotency | Reasons |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for key in ("patch_a", "patch_b"):
            c = data["comparisons"][key]
            reasons = ", ".join(c["reasons"]) if c["reasons"] else "None"
            lines.append(
                f"| `{c['candidate_branch']}` | **{c['verdict']}** | {c['p50_delta_ms']:+.3f} | "
                f"{c['state_ok']} | {c['idempotency_ok']} | {reasons} |"
            )
        lines.append("")
        return "\n".join(lines)

    lines.append("```json")
    lines.append(json.dumps(data, indent=2, default=str))
    lines.append("```")
    return "\n".join(lines)


def format_html(data: dict[str, Any], title: str = "Parallel Universe — Twin Fidelity & Diff Dossier") -> str:
    """Render a self-contained dark-mode interactive HTML Side-by-Side Twin Fidelity & Diff Dossier."""
    fid = data.get("fidelity", {})
    mirror = data.get("mirror", {})
    comparisons = data.get("comparisons", {})
    proposals = data.get("rollout_proposals", {})
    components = mirror.get("components", [])

    comp_rows = ""
    for comp in components:
        mode = str(comp.get("mode", "REAL")).upper()
        badge_cls = "badge-real" if mode == "REAL" else ("badge-stub" if mode == "STUBBED" else "badge-sim")
        comp_rows += (
            f"<tr><td>{html.escape(str(comp.get('name')))}</td>"
            f"<td><span class='badge {badge_cls}'>{html.escape(mode)}</span></td>"
            f"<td>{html.escape(str(comp.get('detail', '')))}</td></tr>"
        )

    branch_cards = ""
    if comparisons:
        for key in ("patch_a", "patch_b"):
            if key not in comparisons:
                continue
            c = comparisons[key]
            p = proposals.get(key, {})
            verdict = c.get("verdict", "UNKNOWN")
            v_cls = "pass" if verdict == "PASS" else "fail"
            reasons_html = "".join(f"<li>{html.escape(r)}</li>" for r in c.get("reasons", [])) or "<li>Zero regressions detected</li>"
            checklist_html = "".join(
                f"<li><strong>Step {item['step']}:</strong> {html.escape(item['title'])} "
                f"<span class='chip'>{html.escape(item['status'])}</span></li>"
                for item in p.get("checklist", [])
            )
            branch_cards += f"""
            <section class="card {v_cls}">
              <div class="card-head">
                <h2>{html.escape(str(c.get('candidate_branch')))}</h2>
                <span class="verdict {v_cls}">{html.escape(verdict)}</span>
              </div>
              <div class="metrics-grid">
                <div><span class="label">p50 Latency</span><strong>{c.get('baseline_p50_ms')} ms &rarr; {c.get('candidate_p50_ms')} ms</strong></div>
                <div><span class="label">p50 Delta</span><strong>{c.get('p50_delta_ms'):+.3f} ms</strong></div>
                <div><span class="label">KS Divergence</span><strong>{c.get('latency_ks_distance')}</strong></div>
                <div><span class="label">Idempotency</span><strong>{'OK' if c.get('idempotency_ok') else 'BROKEN'}</strong></div>
                <div><span class="label">State Hash</span><code>{html.escape(str(c.get('candidate_state_hash')))}</code></div>
                <div><span class="label">Auto-Promoted</span><strong>{p.get('auto_promoted', False)}</strong></div>
              </div>
              <h3>Diff &amp; Invariant Findings</h3>
              <ul>{reasons_html}</ul>
              <h3>Gated Return Ticket ({html.escape(str(p.get('proposal_id', 'n/a')))})</h3>
              <ul class="checklist">{checklist_html}</ul>
            </section>
            """
    else:
        branch_cards = f"<section class='card'><pre>{html.escape(json.dumps(data, indent=2, default=str))}</pre></section>"

    fid_score = fid.get("fidelity_score", 1.0)
    gap_score = fid.get("reality_gap", 0.0)
    certified = fid.get("certified", True)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <style>
    :root {{
      --bg: #0b1020;
      --panel: #131b31;
      --border: #263354;
      --text: #e6edf7;
      --muted: #93a4c7;
      --teal: #2dd4bf;
      --purple: #a78bfa;
      --green: #34d399;
      --red: #f87171;
      --amber: #fbbf24;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 28px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: radial-gradient(circle at top right, #1b1642 0%, var(--bg) 55%);
      color: var(--text);
      line-height: 1.5;
    }}
    header {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      border-bottom: 1px solid var(--border);
      padding-bottom: 16px;
      margin-bottom: 22px;
    }}
    h1 {{ margin: 0; font-size: 1.65rem; color: var(--teal); }}
    .subtitle {{ color: var(--muted); font-size: 0.95rem; margin-top: 4px; }}
    .pill {{
      padding: 6px 14px;
      border-radius: 999px;
      font-weight: 600;
      font-size: 0.85rem;
      background: rgba(45, 212, 191, 0.14);
      border: 1px solid var(--teal);
      color: var(--teal);
    }}
    .summary-bar {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
      gap: 14px;
      margin-bottom: 24px;
    }}
    .stat {{
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 14px 16px;
    }}
    .stat .label {{ display: block; color: var(--muted); font-size: 0.8rem; text-transform: uppercase; }}
    .stat strong {{ font-size: 1.3rem; color: var(--text); }}
    .grid-2 {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(380px, 1fr));
      gap: 20px;
      margin-bottom: 24px;
    }}
    .card {{
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 20px;
    }}
    .card.pass {{ border-top: 4px solid var(--green); }}
    .card.fail {{ border-top: 4px solid var(--red); }}
    .card-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; }}
    .card-head h2 {{ margin: 0; font-size: 1.2rem; }}
    .verdict {{ padding: 4px 12px; border-radius: 8px; font-weight: 700; font-size: 0.85rem; }}
    .verdict.pass {{ background: rgba(52, 211, 153, 0.16); color: var(--green); }}
    .verdict.fail {{ background: rgba(248, 113, 113, 0.16); color: var(--red); }}
    .metrics-grid {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 10px;
      background: rgba(11, 16, 32, 0.55);
      padding: 12px;
      border-radius: 10px;
      margin-bottom: 14px;
    }}
    .metrics-grid .label {{ display: block; font-size: 0.75rem; color: var(--muted); }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 8px; }}
    th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--border); }}
    th {{ color: var(--muted); font-size: 0.82rem; text-transform: uppercase; }}
    .badge {{ padding: 2px 8px; border-radius: 6px; font-size: 0.75rem; font-weight: 700; }}
    .badge-real {{ background: rgba(52, 211, 153, 0.16); color: var(--green); }}
    .badge-stub {{ background: rgba(251, 191, 36, 0.16); color: var(--amber); }}
    .badge-sim {{ background: rgba(167, 139, 250, 0.16); color: var(--purple); }}
    .chip {{
      font-size: 0.72rem;
      padding: 2px 6px;
      border-radius: 4px;
      background: #1e293b;
      color: var(--teal);
      margin-left: 6px;
    }}
    code {{ color: var(--purple); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
    ul {{ padding-left: 18px; }}
    footer {{ color: var(--muted); font-size: 0.85rem; text-align: center; margin-top: 24px; }}
  </style>
</head>
<body>
  <header>
    <div>
      <h1>Parallel Universe &mdash; Side-by-Side Twin Fidelity &amp; Diff Dossier</h1>
      <div class="subtitle">Try the change somewhere reality cannot get hurt.</div>
    </div>
    <span class="pill">Mirror: {html.escape(str(fid.get('mirror_id', 'sandbox')))}</span>
  </header>

  <section class="summary-bar">
    <div class="stat"><span class="label">Fidelity Score</span><strong>{fid_score}</strong></div>
    <div class="stat"><span class="label">Reality Gap</span><strong>{gap_score}</strong></div>
    <div class="stat"><span class="label">Fidelity Gate</span><strong>{'CERTIFIED' if certified else 'REFUSED'}</strong></div>
    <div class="stat"><span class="label">Scrubbed Secrets</span><strong>{mirror.get('scrubbed_env_count', 0)} env vars</strong></div>
  </section>

  <div class="grid-2">
    {branch_cards}
  </div>

  <section class="card">
    <h2>Twin Component Manifest (REAL vs STUBBED vs SIMULATED)</h2>
    <table>
      <thead><tr><th>Component</th><th>Mode</th><th>Boundary Detail</th></tr></thead>
      <tbody>{comp_rows}</tbody>
    </table>
  </section>

  <footer>
    Parallel Universe v0.1.0 &bull; Read-only source guarantee &bull; Auto-promotion disabled by policy
  </footer>
</body>
</html>
"""


def render_output(
    data: dict[str, Any],
    fmt: str,
    *,
    no_color: bool = False,
    title: str = "Parallel Universe",
) -> str:
    """Dispatch output rendering to the requested format."""
    if fmt == "json":
        return format_json(data)
    if fmt == "jsonld":
        return format_jsonld(data)
    if fmt == "markdown":
        return format_markdown(data, title=title)
    if fmt == "html":
        return format_html(data, title=title)
    return format_text(data, no_color=no_color, title=title)
