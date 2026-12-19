# SLO Latency Fast Burn — Page (SloLatencyBurnRateFastPage1h / ...5m)

## Symptom
Latency burn rate for `POST /checkout` is >= 14.4x over the 1h or 5m window. The 95% "faster than 500 ms" SLO error budget is being consumed rapidly (page-worthy).

## How to confirm
- `slu:slo_latency:burn_rate_1h > 14.4` (for 5m) or `slu:slo_latency:burn_rate_5m > 14.4` (for 5m).
- Cross-check `ElevatedLatency`: p95 `http_request_duration_seconds` > 1 s.
- Confirm the `le="0.5"` bucket ratio is collapsing for `route="/checkout"`.

## Likely causes
- Ledger `SIMULATE_DELAY_MS` pushing responses past 500 ms.
- Gateway retry backoff and `CHECKOUT_DEADLINE_MS` inflating checkout duration.
- Ledger overload / `queue_full` shedding causing retries and 504s.

## Mitigation
- Reset ledger delay (`SIMULATE_DELAY_MS=0`) if a drill is active.
- Roll back or restart the slow deployment.
- Throttle incoming load while the ledger recovers.

## How to verify recovery
- `slu:slo_latency:burn_rate_1h` / `..._5m` drop below 14.4 and alerts clear.
- `le="0.5"` ratio returns above 95%; `ElevatedLatency` clears.