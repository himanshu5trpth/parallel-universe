# Parallel Universe Reference Examples

## Example 1: Run the Built-in Two-Branch Demo

Command:
```bash
parallel --format json demo
```

Expected highlights:
- `fidelity.certified`: `true`
- `comparisons.patch_a.verdict`: `"PASS"` (faster p50 latency, idempotency preserved)
- `comparisons.patch_b.verdict`: `"FAIL"` (`idempotency_invariant_broken` + `state_snapshot_diverged`)
- `rollout_proposals.patch_a.auto_promoted`: `false`

## Example 2: Generate Side-by-Side HTML Dossier

Command:
```bash
parallel --format html --output dossier.html demo
```

## Example 3: Verify Policy & Export JSON-LD

```bash
parallel verify
parallel --format jsonld export
```
