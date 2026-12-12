<p align="center">
  <img src="assets/logo.png" width="220" alt="Parallel Universe Mascot" />
</p>

<h1 align="center">Parallel Universe</h1>

<p align="center"><em>Try the change somewhere reality cannot get hurt.</em></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License" /></a>
  <a href="https://github.com/himanshu5trpth/parallel-universe/releases"><img src="https://img.shields.io/badge/Release-v0.1.0-teal.svg" alt="Release v0.1.0" /></a>
  <a href="plugin.json"><img src="https://img.shields.io/badge/Platforms-Claude%20%7C%20Antigravity%20%7C%20Codex-purple.svg" alt="Supported Platforms" /></a>
  <a href=".github/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/himanshu5trpth/parallel-universe/ci.yml?label=CI" alt="CI Status" /></a>
</p>

**Parallel Universe** is a neurosymbolic digital-twin sandbox for testing code and configuration changes before they touch a live workspace. It copies an authorized local directory into a secret-free twin, certifies baseline fidelity against real workload fixtures, forks isolated twin branches, replays deterministic traffic, and produces a gated rollout and rollback checklist without ever auto-promoting to production.

## Why it matters and who benefits

Small patches often pass unit tests yet fail under replay, break idempotency, or shift tail latency in unexpected ways.

- **Developers** can compare two competing patches side by side against the same SQLite state and request trace before committing.
- **Researchers** get deterministic seeded execution, two-sample Kolmogorov-Smirnov latency divergence metrics, and canonical W3C PROV JSON-LD exports.
- **Students and teams** can inspect exactly which parts of a sandbox are `REAL`, `STUBBED`, or `SIMULATED` instead of trusting opaque mocks.

## How it works

![Parallel Universe Quick Overview](assets/overview.png)

## See it run

![Parallel Universe Terminal and HTML Dossier Demo](assets/demo.gif)

Read the full captured output in [assets/demo-transcript.txt](assets/demo-transcript.txt).

## Platform packages

| Host | Manifest / Entry | Command / Slash |
| --- | --- | --- |
| **Claude** | `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json` | `/parallel` |
| **Antigravity** | `plugin.json`, `.agents/plugins/marketplace.json` | `/parallel` |
| **ChatGPT / Codex** | `skills/parallel/SKILL.md`, `parallel mcp` | `parallel` / `universe` |
| **CLI / Direct ZIP** | `parallel`, `parallel.cmd`, `universe`, `universe.cmd` | `parallel --help` |

## Install

### Claude
```bash
claude plugin marketplace add himanshu5trpth/parallel-universe
claude plugin install parallel-universe
```

### Antigravity
```bash
git clone https://github.com/himanshu5trpth/parallel-universe.git ~/.gemini/antigravity/plugins/parallel-universe
```

### ChatGPT / Codex (MCP + Skill)
```bash
pip install git+https://github.com/himanshu5trpth/parallel-universe.git
parallel mcp
```

### Local pip or direct ZIP download
```bash
git clone https://github.com/himanshu5trpth/parallel-universe.git
cd parallel-universe
pip install -e .
```
Or download the repository ZIP from GitHub and run `./parallel --help` (POSIX) or `parallel.cmd --help` (Windows).

## Quick start

```bash
# 1. Check runtime health and policy invariants
parallel doctor

# 2. Run the bundled Patch A (pass) vs Patch B (broken idempotency) demo
parallel demo

# 3. Export the dark-mode Side-by-Side Twin Fidelity & Diff Dossier
parallel --format html --output dossier.html demo
```

## Detailed workflow

![Parallel Universe Full Component Architecture](assets/architecture.png)

1. **Mirror Maker & Reality Gap (`mirror`, `fidelity`)**: Copies an authorized local directory into an isolated sandbox directory while excluding `.env`, `.pem`, `.key`, and secret environment variables. Builds an explicit `REAL`, `STUBBED`, and `SIMULATED` component manifest and runs baseline equivalence checks. If `fidelity_score` falls below tolerance or `stub_ratio` is too high, certification is refused.
2. **Universe Fork & Trial Run (`fork`, `apply`, `run`)**: Forks immutable twin branches from a mirrored snapshot, applies structured patches gated by digest-bound `ActionIntent` and path containment, and replays identical deterministic workload fixtures under process timeout caps.
3. **Impact Ledger & Return Ticket (`compare`, `propose-rollout`, `destroy`)**: Diffs exit codes, inferred JSON schemas, SQLite state hashes, latency distributions (p50/p95 delta and KS distance), and idempotency invariants. Emits a human-gated rollout and rollback checklist (auto-promotion is disabled by policy) and destroys temporary branches cleanly.

## Commands and options

Global options:
- `--help`, `--version`
- `--config <path>`: JSON `SandboxPolicy` override
- `--state-dir <dir>`: Sandbox ledger directory (default `.parallel-universe`)
- `--output <path>`, `-o <path>`: Write output to file
- `--format {text,json,jsonld,markdown,html}`, `-f`: Output format
- `--verbose`, `-v` / `--quiet`, `-q`
- `--dry-run`: Preview operations without mutating twin state
- `--no-color`: Disable ANSI terminal colors

Subcommands:
- `doctor`, `demo`, `inspect`, `mirror`, `fidelity`, `fork`, `apply`, `run`, `compare`, `propose-rollout`, `destroy`, `verify`, `export`, `mcp`, `install-host {claude,antigravity,codex}`

## Testing

```bash
python -m unittest discover -s tests -v
```

## License

MIT License. Copyright (c) 2026 Himanshu Tripathi. See [LICENSE](LICENSE).
