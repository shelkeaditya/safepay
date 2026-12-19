# Elevated Latency (ElevatedLatency)

## Symptom
p95 latency for a route is above 1 s over the last 2 minutes. Clients experience slow `POST /checkout` responses.

## How to confirm
- `histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[1m])) by (le, route)) > 1.0`
- Identify which route (checkout-gateway :8000 vs ledger-service :8001) is slow from the `route` label.
- Check ledger `SIMULATE_DELAY_MS` via `GET /admin/faults`.

## Likely causes
- Ledger fault injection delay (`SIMULATE_DELAY_MS`) adding artificial latency.
- Ledger overloaded / queue full causing slow processing.
- High retry volume from gateway amplifying load on the ledger.
- Slow downstream/Redis.

## Mitigation
- Reset ledger delay: set `SIMULATE_DELAY_MS=0` via `POST /admin/faults`.
- Scale ledger-service/worker-queue if overloaded.
- Reduce load (stop loadgen) while investigating.

## How to verify recovery
- p95 latency drops below 1 s for 2m and the `ElevatedLatency` alert resolves.
- Latency histogram bucket `le="0.5"` ratio returns to baseline.