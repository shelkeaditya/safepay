# High 5xx Error Rate (High5xxErrorRate)

## Symptom
More than 10% of requests are returning 5xx errors over the last 1 minute. Clients see `502 upstream_unavailable`, `504 upstream_timeout`, or `500 injected_failure` responses on `POST /checkout`.

## How to confirm
- `sum(rate(http_requests_total{status=~"5.."}[1m])) / sum(rate(http_requests_total[1m])) > 0.10`
- Check `kubectl -n safepay get pods` for restarting/crashing gateway or ledger pods.
- `curl http://ledger-service:8001/admin/faults` to see if fault injection is enabled.

## Likely causes
- Ledger fault injection active (`error_rate` > 0) returning 500.
- Ledger slow/delayed (`SIMULATE_DELAY_MS`) causing gateway timeouts → 504.
- Ledger 5xx or connection errors → gateway 502 after retries exhausted.
- Queue full on ledger → 503 shed.

## Mitigation
- Reset faults: `curl -X POST ledger-service:8001/admin/faults -d '{"delay_ms":0,"error_rate":0,"error_mode":"before_commit"}'`.
- If ledger is unhealthy, restart/rollout the ledger deployment.
- If a bad deploy introduced errors, roll back ledger-service/checkout-gateway.

## How to verify recovery
- 5xx error rate falls below 10% for 1m and the `High5xxErrorRate` alert resolves.
- `POST /checkout` smoke test returns 200/201 consistently.