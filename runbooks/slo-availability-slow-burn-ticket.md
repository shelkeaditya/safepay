# SLO Availability Slow Burn — Ticket (SloAvailabilityBurnRateSlowTicket6h / ...30m)

## Symptom
Availability burn rate for `POST /checkout` is >= 6x over the 6h or 30m window. The 99.5% availability SLO error budget is being consumed faster than the allowable slow-burn rate (ticket-worthy).

## How to confirm
- `slu:slo_availability:burn_rate_6h > 6` (for 30m) or `slu:slo_availability:burn_rate_30m > 6` (for 30m).
- Review `http_requests_total{route="/checkout",status=~"5.."}` trend over the last 6h.
- Check whether faults were left on after a prior drill.

## Likely causes
- Intermittent ledger errors (occasional 500/502/504) not severe enough to trigger fast burn.
- Fault injection re-enabled periodically.
- Slow leak: rare lost-lock / retry storms converting to 5xx.

## Mitigation
- Create a ticket to investigate and fix the recurring 5xx source.
- Confirm no fault injection is left enabled (`GET /admin/faults` → error_rate=0).
- If persistent, roll back the recent change that introduced the errors.

## How to verify recovery
- `slu:slo_availability:burn_rate_6h` drops below 6 and slow-burn alerts clear.
- 5xx rate trends back to baseline over the 6h window.