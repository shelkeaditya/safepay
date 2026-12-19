# SLO register — POST /checkout (gateway)

Service level objectives for `POST /checkout` on `checkout-gateway`, measured over a
**28-day rolling window** (40,320 minutes). Metrics come from the gateway's Prometheus
endpoint (`:8000/metrics`) as documented in the README:

- `http_requests_total{method,route,status}` — request counter
- `http_request_duration_seconds{route}` — latency histogram, buckets
  `(.005, .01, .025, .05, .1, .2, .3, .5, .75, 1, 2, 5)`

`/healthz` and `/metrics` are excluded from SLI computation (we filter `route="/checkout"`).

The **0.5 s histogram bucket exists** in the code: both
`services/checkout-gateway/app.py` (line 22) and
`services/ledger-service/app.py` (line 25) define
`buckets=(.005, .01, .025, .05, .1, .2, .3, .5, .75, 1, 2, 5)`, so the 500 ms latency
SLI can be computed directly from `http_request_duration_seconds_bucket{le="0.5"}`. No
code change is required.

---

## SLI 1 — Availability

**Definition:** proportion of `POST /checkout` requests that do not return a 5xx,
excluding 4xx (client errors are not counted against availability).

```
availability = (requests not 4xx and not 5xx) / (requests not 4xx)
```

**PromQL (28d window):**

```promql
sum(rate(http_requests_total{route="/checkout",method="POST",status!~"4..",status!~"5.."}[28d]))
/
sum(rate(http_requests_total{route="/checkout",method="POST",status!~"4.."}[28d]))
```

**Target:** 99.5%

**Error budget:** 0.5% of eligible requests over 28 days.

| Unit | Budget |
|------|--------|
| Minutes (of 28-day window) | 0.5% × 40,320 min = **≈202 minutes** of 5xx-equivalent |
| Requests | **0.5% of total** POST /checkout requests (excl. 4xx) over 28d (traffic-dependent) |

**What burns it:** 5xx responses from the gateway/ledger — ledger injected faults
(500), upstream timeouts surfaced as 502/504, connection errors, and lost-lock
409s that the gateway converts to 502. Each 5xx consumes budget; 4xx responses are
excluded and do not burn availability budget.

---

## SLI 2 — Latency

**Definition:** proportion of `POST /checkout` requests faster than 500 ms.

```
latency_good = (requests with duration < 0.5 s) / (all requests)
```

**PromQL (28d window):**

```promql
sum(rate(http_request_duration_seconds_bucket{route="/checkout",le="0.5"}[28d]))
/
sum(rate(http_request_duration_seconds_count{route="/checkout"}[28d]))
```

**Target:** 95%

**Error budget:** 5% of requests may be ≥ 500 ms over 28 days.

| Unit | Budget |
|------|--------|
| Minutes (of 28-day window) | n/a — this is a per-request percentile, not a wall-clock budget. The window is 40,320 minutes; the budget is expressed as a fraction of request volume. |
| Requests | **5% of total** POST /checkout requests over 28d may be ≥ 500 ms (traffic-dependent) |

**What burns it:** slow ledger responses (`SIMULATE_DELAY_MS`), gateway retry backoff
and deadline (`CHECKOUT_DEADLINE_MS=2500`) producing 504s, `queue_full` shedding
(503), and any upstream latency that pushes a checkout past 500 ms. Each request ≥ 500 ms
consumes budget.

---

## Recording rules & alerts

See `observability/slo-rules.yml` for Prometheus recording rules (SLI ratios and burn
rates over 5m, 30m, 1h, 6h and 28d windows) and multi-window multi-burn-rate alerts:

- **Fast burn (page):** burn rate ≥ 14.4× over the 1h and 5m windows, `severity: critical`
- **Slow burn (ticket):** burn rate ≥ 6× over the 6h and 30m windows, `severity: warning`

Runbooks live in `runbooks/`.

## Prometheus retention

Prometheus retention is set to **30 days** (`--storage.tsdb.retention.time=30d` in
`docker-compose.obs.yml`). This must be **at least the SLO window** (28 days) so that
the full 28-day SLI evaluation window is available in Prometheus for burn-rate
calculation. If retention is ever reduced below 28 days, SLO burn-rate alerts and
recording rules will operate on incomplete data.

## Note on /admin/faults

The `POST /admin/faults` endpoint on ledger-service sets **in-memory fault-injection
flags on a single pod only**. In a multi-replica deployment, updating one pod does not
affect the others. To target a specific pod directly (e.g. for a chaos drill on one
replica), use `kubectl port-forward`:

```bash
kubectl -n safepay port-forward pod/ledger-service-<hash> 8001:8001
curl -s -X POST http://localhost:8001/admin/faults \
  -H 'Content-Type: application/json' -d '{"delay_ms":1500,"error_rate":0.3}'
```
