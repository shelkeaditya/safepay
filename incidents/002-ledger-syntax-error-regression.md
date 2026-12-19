# Incident 002: Ledger syntax error regression

Status: Resolved
Date: 2026-12-19
Severity: P2 (lab)

## Summary
Commit 93c0494 "flow" introduced a Python SyntaxError in services/ledger-service/app.py, removed lock release on the load-shed branch, and replaced the gateway /metrics route with /health. The commit went unnoticed on main for ~16 hours and was deployed to k3s, causing ledger pods to CrashLoopBackOff and the gateway to return 504 upstream_timeout.

## Impact
- Ledger-service pods in CrashLoopBackOff after deployment to k3s (~16:25 IST)
- Gateway returned 504 upstream_timeout (3 attempts) because there was no ledger reachable
- Prometheus could not scrape the gateway (/metrics route removed), so SLO queries would have had no data
- Lock no longer released on queue-full (load-shed) branch, so shed requests could retain stale locks

## Timeline
- 2026-12-19 00:47 IST: Commit 93c0494 "flow" merged to main, touching services/ledger-service/app.py and services/checkout-gateway/app.py
- ~16:25 IST: Deployed to k3s; ledger pods enter CrashLoopBackOff; gateway returns 504 upstream_timeout
- ~17:08 IST: Detected by reading kubectl logs deploy/ledger-service (SyntaxError traceback at line 132)
- ~17:15 IST: Fixed in commit b1fdc67; rebuilt images, imported, kubectl rollout restart
- ~17:30 IST: Verified both ledger and gateway pods 1/1 Running; checkout 200; idempotent replay returns same charge_id with Idempotent-Replay: true; /metrics returns Prometheus data

## Detection
Manual detection at ~17:08 IST by reading kubectl logs deploy/ledger-service, which showed the SyntaxError traceback. No alert fired; there was no CI and no monitoring alert for the condition.

## Root cause
Commit 93c0494 "flow" reached main without any automated checks:
- In services/ledger-service/app.py, the _LUA_RELEASE_LOCK string constant was pasted inside the charge() function between `except WatchError` and `except RuntimeError`, leaving `except RuntimeError:` unindented, a Python SyntaxError at line 132.
- The same commit removed `await r.delete(key)` from the queue-full (load-shed) branch without a replacement, so the lock was no longer released when shedding.
- In services/checkout-gateway/app.py, the /metrics route was replaced by a new /health route, so Prometheus could not scrape the gateway.

Contributing factors: no CI pipeline, no py_compile check, and the code was not run in Docker Compose after the commit, so the syntax error was never caught before deployment.

## Resolution
Fixed in commit b1fdc67 (~17:15 IST):
- Moved the Lua constant to module level in services/ledger-service/app.py
- Restored except block alignment
- Restored lock release on shed using the token-checked Lua script
- Restored /metrics route
- Removed the duplicate /health route
Rebuilt images, imported into k3s nodes, ran `kubectl rollout restart`. Verified ~17:30 IST: both ledger and gateway pods 1/1 Running; first checkout returns 200; same Idempotency-Key replayed with same charge_id and Idempotent-Replay: true header; /metrics returns Prometheus data.

## What went well
- Idempotency lock + replay worked correctly after the fix
- `kubectl rollout restart` was quick
- The problem was found from container logs

## What went poorly
- No CI pipeline existed to catch the syntax error
- Changes to services/ were not tested in Compose or otherwise after the commit
- The environment used for the fix had no Python or Docker, so the fix was only visually reviewed
- smoke.py and fault_matrix.py had not been re-run after the fix (not verified)

## Action items

| ID | Action | Owner | Status |
|---|---|---|---|
| A1 | Add GitHub Actions with py_compile, scripts/smoke.py against Compose, Trivy | me | Not started |
| A2 | Add a test that GET /metrics returns 200 on each service | me | Not started |
| A3 | Require a passing check before pushing to main | me | Not started |
| A4 | Re-run smoke.py and fault_matrix.py on the fixed code | me | Not started |
