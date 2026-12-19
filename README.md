# safepay — payment reliability lab

Synthetic checkout/payment system for practicing SRE: idempotency, timeouts, retries, backpressure, SLOs, chaos drills.
No real money. All failures are controllable flags.

```
client ──► checkout-gateway :8000 ──► ledger-service :8001 ──► Redis :6379 ◄── worker-queue :8002
           (timeouts, retries,        (idempotency, faults,     (idempotency records, ledger entries,
            X-Request-ID)             atomic commit + outbox)   task queue)
                              └─ Prometheus :9090 ──► Grafana :3000
```

Six containers run under Docker Compose: `checkout-gateway`, `ledger-service`, `worker-queue`, `redis`, `prometheus`, `grafana`.

| Service | Port | Role |
|---|---|---|
| checkout-gateway | 8000 | Public checkout API; stateless, owns timeouts/retries/correlation IDs |
| ledger-service | 8001 | Payment processor with Redis-backed idempotency + fault injection |
| worker-queue | 8002 | Settlement/notification task consumer (transactional outbox) |
| redis | 6379 | Idempotency locks + results + ledger entries |
| prometheus | 9090 | Metrics scraping |
| grafana | 3000 | Dashboards (SafePay SRE Lab Overview) |

## Requirements

- Docker + Docker Compose
- Python 3 — only for the client-side scripts; the services themselves run in containers
- `pip install httpx` — needed by `smoke.py`, `fault_matrix.py`, `loadgen.py`, `reconcile.py`, `release_gate.py`

## Quick start

```bash
# Bring the stack up reproducibly on WSL2 (run from bash, or via `wsl -u root`)
./scripts/start-stack.sh

# All containers should be healthy, then run the smoke test
python3 scripts/smoke.py
```

```bash
# Teardown
./scripts/stop-stack.sh
```

Or with plain Docker Compose:

```bash
docker compose up -d --build
docker compose ps          # expect 6 healthy containers
```

## Run

See Quick start above to bring the stack up, then run the scripts under `scripts/`. Every service exposes `/healthz` and `/metrics`.

## API contract

### `POST /checkout` (gateway)
Headers: `Idempotency-Key` (required, ≤128 chars, client-generated), `X-Request-ID` (optional; generated if absent).
Body: `{"order_id": "o-1", "merchant_id": "m-1", "amount_minor": 49900, "currency": "INR"}` (integer minor units).

| Status | Body `error` | Meaning |
|---|---|---|
| 200 | – | `{charge_id, status:"succeeded", order_id, amount_minor, currency, request_id}`. `Idempotent-Replay: true` if cached. |
| 400 | `missing_or_invalid_idempotency_key` | |
| 422 | validation / `idempotency_key_reuse` | Bad body, or same key with a different payload. Never retried. |
| 409 | `request_in_progress` | Original request still running after retries exhausted. Safe to retry with the same key. |
| 502 | `upstream_unavailable` | Ledger 5xx / connection errors after retries. Safe to retry with the same key. |
| 504 | `upstream_timeout` | Ledger too slow within the deadline. **Outcome unknown** — retry with the same key. |

Always returns `X-Request-ID` and `X-Attempts` (ledger calls made).

### `POST /charge` (ledger)
Same headers and body (the gateway forwards the client's key unchanged on every retry). Returns 200 / 400 / 422 as above, plus:

| Status | `error` | Meaning |
|---|---|---|
| 409 | `request_in_progress` | Same key is currently executing. `Retry-After: 1`. |
| 500 | `injected_failure` | Fault injection. |
| 503 | `queue_full` | Load shed: `queue:tasks` depth ≥ `QUEUE_MAX_DEPTH`. `Retry-After: 2`. Key released. |

### Idempotency state machine (ledger, Redis key `idem:<key>`)
```
 (none) --SET NX--> IN_PROGRESS --atomic commit--> COMPLETED (cached 24h)
                        |  fail before commit: DEL key (retry runs cleanly)
                        |  crash / pod killed: lock expires after LOCK_TTL (30s), then retry runs
```
Each record stores a SHA-256 fingerprint of the body. Second request with the same key:

| Existing record | Result |
|---|---|
| none | Claim it, execute |
| fingerprint differs | 422 `idempotency_key_reuse` |
| `IN_PROGRESS` | 409 `request_in_progress` (no second execution) |
| `COMPLETED` | Cached response, `Idempotent-Replay: true`, no side effect |

**Commit is one Redis transaction** (`WATCH` + `MULTI`): ledger entry + two follow-up tasks (settlement, notification) + `COMPLETED` record.
So tasks are enqueued exactly once per charge (a mini transactional outbox), and a request whose lock expired mid-flight cannot commit over a newer owner.

### Fault injection (ledger)
| Env var / runtime field | Default | Effect |
|---|---|---|
| `SIMULATE_DELAY_MS` / `delay_ms` | 0 | Sleep after claiming the key, before commit |
| `SIMULATE_ERROR_RATE` / `error_rate` | 0 | Probability (0–1) of a 500 |
| `SIMULATE_ERROR_MODE` / `error_mode` | `before_commit` | `before_commit`: fail, no side effect, key released. `after_commit`: charge is durable, caller still gets 500 (**lost ack**) |

Runtime control for drills (no restart): `POST :8001/admin/faults` with e.g. `{"delay_ms":1500,"error_rate":0.3}`; `GET` reads them.
Ground truth for "did the side effect run once?": `GET :8001/admin/entries?idempotency_key=<key>` → `{"count": 1, ...}`.

### Gateway resilience knobs
`UPSTREAM_TIMEOUT_MS=800` (per attempt) · `CHECKOUT_DEADLINE_MS=2500` (total budget) · `MAX_RETRIES=2` ·
`RETRY_BACKOFF=jitter|none` (full jitter vs naive immediate retry, for drill 2) · `RETRY_BASE_MS=50` · `RETRY_CAP_MS=400`.
Retried: timeouts, connection errors, 5xx, 409. Not retried: other 4xx.

### Worker
`WORKER_CONCURRENCY=4` caps in-flight tasks; a slot is taken *before* dequeuing, so excess work stays visible as queue depth.
`TASK_DURATION_MS=200` simulates the downstream. Reliable queue: `BLMOVE queue:tasks → queue:processing`, `LREM` on success.
Duplicate deliveries are skipped via `task_done:<task_id>`.

## Metrics (for Phase 2 SLOs)
- Gateway/ledger: `http_requests_total{method,route,status}`, `http_request_duration_seconds{route}` (buckets include 0.2/0.3/0.5/1s).
  `/healthz` and `/metrics` are excluded.
- Gateway: `gateway_upstream_attempts_total{outcome}`, `gateway_upstream_retries_total`.
- Ledger: `ledger_charge_outcomes_total{outcome=committed|replayed|in_progress|key_reuse|injected_error|shed|lost_lock}`.
- Worker: `worker_queue_depth`, `worker_processing_depth`, `worker_tasks_in_flight`, `worker_tasks_total{type,result}`, `worker_task_age_seconds`.

## Phase 1 findings / known gaps (seeds for later drills)

See [`docs/GAPS.md`](docs/GAPS.md) for the full gaps register.

- **Smoke test, 30 concurrent duplicates, 400ms ledger delay:** exactly 1 ledger entry, but 27/30 callers got `409` because the gateway
  retries `409` after ~50–100ms and gives up before the original finishes. Side effects are safe; availability is not. Candidate fix: honor `Retry-After`
  on 409. Good material for incident #1.
- Retry amplification is already visible (61 retries for ~40 requests); drill 2 will quantify it with `RETRY_BACKOFF=none` vs `jitter` + a retry budget / rate limit.
- A worker crash leaves tasks in `queue:processing`; a recovery sweep is not built yet (pod-failure drill).
- `/admin/*` is unauthenticated: lab only, never expose it outside the cluster.
- One uvicorn process per container so Prometheus metrics stay correct; scale with replicas.

## Run (Phase 2 - Observability)

```bash
# Start observability overlay
docker compose -f docker-compose.yml -f docker-compose.obs.yml up -d --build

# Prometheus targets should be UP for:
#   checkout-gateway:8000, ledger-service:8001, worker-queue:8002
# Grafana: http://localhost:3000 — dashboard "SafePay SRE Lab Overview"
#   (provisioned from observability/grafana/dashboards/safepay-overview.json)

# Alert rules in observability/alerts.yml:
#   - High5xxErrorRate: >10% 5xx over 1m
#   - ElevatedLatency: p95 latency > 1s over 2m
#   - QueueDepthSaturation: worker_queue_depth > 800
#   - LedgerInjectedErrors: injected_error counter > 0
```

## Run (Phase 3 - Reconciliation & Release Gate)

```bash
# Reconcile ledger/redis consistency
python3 scripts/reconcile.py          # exit 0 if consistent, non-zero if drifted

# Release gate SLO check
python3 scripts/release_gate.py       # exit 0 (healthy) or 1 (SLO/burn breach)

# Fault matrix drills
python3 scripts/fault_matrix.py       # 7 checks: idempotency, concurrency, delays, faults
```

## Scripts

| Script | Purpose |
|---|---|
| `scripts/smoke.py` | Phase 1 smoke: happy path, key reuse (422), missing key (400), concurrent duplicates → 1 entry, timeout/retry → 1 entry, lost-ack replay → 1 entry (6 checks) |
| `scripts/fault_matrix.py` | Repeatable idempotency + fault-injection + telemetry checks (7 checks): concurrent dedupe, fingerprint binding, delay metering, before-commit failure, after-commit lost ack, fault reset, histogram observations |
| `scripts/loadgen.py` | Steady load to `POST /checkout` with `--rps`, `--duration`, `--repeat-ratio` |
| `scripts/reconcile.py` | Ledger/Redis reconciliation: detects and expires orphaned in-progress idempotency locks |
| `scripts/release_gate.py` | SLO/burn check over a 5-minute lookback: 5xx rate, p95 latency, injected errors |
| `scripts/start-stack.sh` | Reproducible stack bring-up on WSL2 (iptables-legacy, bridge-nf workaround, iptables rules, health wait) |
| `scripts/stop-stack.sh` | Clean `docker compose down --remove-orphans` |

Run any script with `python3 scripts/<name>.py` after `pip install httpx`.

## Fault drills

Faults live on the ledger and can be flipped at runtime:

```bash
# Slow the ledger so the gateway times out
curl -s -X POST http://localhost:8001/admin/faults \
  -H 'Content-Type: application/json' -d '{"delay_ms":1500,"error_rate":0}'

# Inject failures before commit (claim released, safe to retry)
curl -s -X POST http://localhost:8001/admin/faults \
  -H 'Content-Type: application/json' -d '{"error_rate":1.0,"error_mode":"before_commit"}'

# Inject failures after commit (ack lost; retry replays cached result, no double charge)
curl -s -X POST http://localhost:8001/admin/faults \
  -H 'Content-Type: application/json' -d '{"error_rate":1.0,"error_mode":"after_commit"}'

# Reset to healthy
curl -s -X POST http://localhost:8001/admin/faults \
  -H 'Content-Type: application/json' -d '{"delay_ms":0,"error_rate":0,"error_mode":"before_commit"}'
```

Then re-run `scripts/smoke.py` or `scripts/fault_matrix.py` to verify idempotency holds under each fault.

## Makefile

Targets: `make up` (start stack + observability), `make down`, `make demo` (start + loadgen), `make smoke`, `make fault_matrix`, `make reconcile`, `make gate` (release gate), `make fault-on` / `make fault-off`, `make drill-lost-ack`, `make help`.

## Incidents

See `incidents/001-wsl2-bridge-redis-timeout.md` for the WSL2 bridged-traffic / Redis timeout post-mortem that motivated the iptables rules in `scripts/start-stack.sh`.
