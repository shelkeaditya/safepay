# CLAUDE.md — guidance for AI assistants working in safepay

This is a payment reliability lab for practising SRE. Synthetic, no real money.

Key conventions:

- Do not change anything under `services/` without explicit instruction.
- Keep the README short; move technical design detail to `docs/DESIGN.md`.
- Every relative link in the README must point to a file that exists.
- No emojis, no marketing language, no unverified claims.
- Before committing, run `git status` and `git diff --stat` and wait for approval.

Useful files:

- `README.md` — short overview, quick start, status table, limitations.
- `docs/DESIGN.md` — API contract, idempotency state machine, fault injection, gateway knobs, worker, metrics.
- `docs/SLO.md` — two SLOs (availability 99.5%, latency p95 < 500 ms) with PromQL.
- `docs/GAPS.md` — known-gaps register.
- `incidents/` — postmortems.
- `k8s/` — Kustomize manifests for k3s.
- `scripts/` — smoke.py, fault_matrix.py, loadgen.py, reconcile.py, release_gate.py.
- `docker-compose.yml`, `docker-compose.obs.yml` — Docker Compose stacks.
