# SLO Availability Fast Burn — Page (SloAvailabilityBurnRateFastPage1h / ...5m)

## Symptom
Availability burn rate for `POST /checkout` is >= 14.4x over the 1h or 5m window. The 99.5% availability SLO error budget is being consumed rapidly (page-worthy).

## How to confirm
- `slu:slo_availability:burn_rate_1h > 14.4` (for 5m) or `slu:slo_availability:burn_rate_5m > 14.4` (for 5m).
- Cross-check with `High5xxErrorRate` alert: `sum(rate(http_requests_total{status=~"5.."}[1m])) / sum(rate(http_requests_total[1m]))`.
- Identify failing route/status from `http_requests_total{route="/checkout",status=~"5.."}`.

## Likely causes
- Ledger fault injection (500s) or delays causing 502/504 from the gateway.
- Ledger or gateway pod crashes/restarts.
- Upstream (Redis) outage causing connection errors.
- A bad deploy introducing errors.

## Mitigation
- Reset ledger faults (`error_rate=0`, `delay_ms=0`) if a drill is active.
- Roll back the offending deployment (checkout-gateway or ledger-service).
- Restart unhealthy pods; scale if overloaded.

## How to verify recovery
- `slu:slo_availability:burn_rate_1h` and `..._5m` drop below 14.4 and alerts resolve.
- 5xx rate falls below the 10% threshold; `High5xxErrorRate` clears.