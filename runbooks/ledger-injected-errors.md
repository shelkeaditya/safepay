# Ledger Injected Errors (LedgerInjectedErrors)

## Symptom
Fault injection is active on ledger-service; one or more `injected_error` outcomes recorded in the last 5 minutes.

## How to confirm
- `increase(ledger_charge_outcomes_total{outcome="injected_error"}[5m]) > 0`
- `GET ledger-service:8001/admin/faults` shows `error_rate` > 0.

## Likely causes
- Intentional chaos drill (before_commit or after_commit fault mode) left running.
- Fault was not reset after a drill/test.

## Mitigation
- Reset faults: `POST ledger-service:8001/admin/faults` with `{"delay_ms":0,"error_rate":0,"error_mode":"before_commit"}`.

## How to verify recovery
- `ledger_charge_outcomes_total{outcome="injected_error"}` stops increasing.
- `GET /admin/faults` shows `error_rate: 0`.