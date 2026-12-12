---
name: parallel
description: Try the change somewhere reality cannot get hurt. Mirror a local service into a secret-free sandbox twin, certify baseline fidelity, fork branches, replay deterministic workloads, and emit gated rollout checklists.
---

# Parallel Universe (`/parallel`)

Use this skill whenever an operator wants to test a code or configuration change safely before touching a live system.

## Commands

- CLI: `parallel <subcommand>` or `universe <subcommand>`
- Slash command: `/parallel`

## Core Workflow

1. **Mirror Maker & Reality Gap**: Run `parallel mirror <dir>` and `parallel fidelity <mirror_id>`. Refuse high-confidence claims if `certified` is `false`.
2. **Universe Fork & Trial Run**: Run `parallel fork <mirror_id> <branch>`, `parallel apply <branch_id> <patch.json>`, and `parallel run <branch_id>`.
3. **Impact Ledger & Return Ticket**: Run `parallel compare <base_run> <cand_run>`, `parallel propose-rollout <base_run> <cand_run>`, and `parallel destroy <branch_id>`.

## Safety Rules

- Source directories are read-only; secrets (`.env`, `.pem`, `.key`, `*TOKEN*`, `*SECRET*`) are never inherited.
- Auto-promotion to live systems is always disabled.
- Use `references/examples.md` for expected input/output formats and `scripts/run_twin_trial.py` for scripted runs.
