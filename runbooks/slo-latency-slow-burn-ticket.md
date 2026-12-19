# SLO Latency Slow Burn — Ticket (SloLatencyBurnRateSlowTicket6h / ...30m)

## Symptom
Latency burn rate for `POST /checkout` is >= 6x over the 6h or 30m window. The 95% "faster than 500 ms" SLO error budget is being consumed faster than the allowable slow-burn rate (ticket-worthy).

## How to confirm
- `slu:slo_latency:burn_rate_6h > 6` (for 30m) or `slu:slo_latency:burn_rate_30m > 6` (for 30m).
- Check `http_request_duration_seconds_bucket{route="/checkout",le="0.5"}` ratio trend over 6h.
- Look for periodic ledger delays or retry amplification (G4 in docs/GAPS.md).

## Likely causes
- Recurring moderate ledger delays (e.g. scheduled background work, intermittent `SIMULATE_DELAY_MS`).
- Retry amplification increasing effective latency.
- Resource contention on the ledger/worker nodes.

## Mitigation
- Create a ticket to investigate the recurring latency source.
- Confirm fault injection is off; review recent deploys/config changes.
- Consider adding a retry budget (G4) to bound retry-driven latency.

## How to verify recovery
- `slu:slo_latency:burn_rate_6h` drops below 6 and slow-burn alerts clear.
- `le="0.5"` ratio trends back above 95% over the 6h window.