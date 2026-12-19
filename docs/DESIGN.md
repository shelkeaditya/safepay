# Reliability design — safepay

This document holds the detailed design that the README summarises. It is the
single source of truth for how idempotency, retries, load shedding, and fault
injection work in the lab.

## API contract

### `POST /checkout` (gateway)

Headers: `Idempotency-Key` (required, ≤128 chars, client-generated),
`X-Request-ID` (optional; generated if absent).

Body: `{"order_id": "o-1", "merchant_id": "m-1", "amount_minor": 49900,
"currency": "INR"}` (integer minor units).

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

Same headers and body (the gateway forwards the client's key unchanged on every
retry). Returns 200 / 400 / 422 as above, plus:

| Status | `error` | Meaning |
|---|---|---|
| 409 | `request_in_progress` | Same key is currently executing. `Retry-After: 1`. |
| 500 | `injected_failure` | Fault injection. |
| 503 | `queue_full` | Load shed: `queue:tasks` depth ≥ `QUEUE_MAX_DEPTH`. `Retry-After: 2`. Key released. |

## Idempotency state machine (ledger, Redis key `idem:<key>`)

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

**Commit is one Redis transaction** (`WATCH` + `MULTI`): ledger entry + two
follow-up tasks (settlement, notification) + `COMPLETED` record. So tasks are
enqueued exactly once per charge (a mini transactional outbox), and a request
whose lock expired mid-flight cannot commit over a newer owner.

## Fault injection (ledger)

| Env var / runtime field | Default | Effect |
|---|---|---|
| `SIMULATE_DELAY_MS` / `delay_ms` | 0 | Sleep after claiming the key, before commit |
| `SIMULATE_ERROR_RATE` / `error_rate` | 0 | Probability (0–1) of a 500 |
| `SIMULATE_ERROR_MODE` / `error_mode` | `before_commit` | `before_commit`: fail, no side effect, key released. `after_commit`: charge is durable, caller still gets 500 (**lost ack**) |

Runtime control for drills (no restart): `POST :8001/admin/faults` with e.g.
`{"delay_ms":1500,"error_rate":0.3}`; `GET` reads them.

Ground truth for "did the side effect run once?":
`GET :8001/admin/entries?idempotency_key=<key>` → `{"count": 1, ...}`.

## Gateway resilience knobs

`UPSTREAM_TIMEOUT_MS=800` (per attempt) · `CHECKOUT_DEADLINE_MS=2500` (total
budget) · `MAX_RETRIES=2` · `RETRY_BACKOFF=jitter|none` (full jitter vs naive
immediate retry, for drill 2) · `RETRY_BASE_MS=50` · `RETRY_CAP_MS=400`.

Retried: timeouts, connection errors, 5xx, 409. Not retried: other 4xx.

## Worker

`WORKER_CONCURRENCY=4` caps in-flight tasks; a slot is taken *before*
dequeuing, so excess work stays visible as queue depth.

`TASK_DURATION_MS=200` simulates the downstream. Reliable queue:
`BLMOVE queue:tasks → queue:processing`, `LREM` on success.

Duplicate deliveries are skipped via `task_done:<task_id>`.

## Metrics (for Phase 2 SLOs)

- Gateway/ledger: `http_requests_total{method,route,status}`,
  `http_request_duration_seconds{route}` (buckets include 0.2/0.3/0.5/1s).
  `/healthz` and `/metrics` are excluded.
- Gateway: `gateway_upstream_attempts_total{outcome}`,
  `gateway_upstream_retries_total`.
- Ledger: `ledger_charge_outcomes_total{outcome=committed|replayed|in_progress|key_reuse|injected_error|shed|lost_lock}`.
- Worker: `worker_queue_depth`, `worker_processing_depth`,
  `worker_tasks_in_flight`, `worker_tasks_total{type,result}`,
  `worker_task_age_seconds`.