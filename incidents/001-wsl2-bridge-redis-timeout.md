# Incident 001: WSL2 Docker Networking and SafePay Observability

**Status:** Resolved and verified  
**Date:** 2026-12-18  
**Severity:** P1 during the original outage  
**Scope:** WSL2 Docker networking, core SafePay services, and Phase 2 telemetry  

## Summary

SafePay initially selected Docker subnet 172.18.0.0/16, which overlapped a Docker network already allocated on this host. Compose could not create its project network (invalid pool request: Pool overlaps with other one on this address space). SafePay now uses 172.20.0.0/16. The WSL bridge networking workaround is applied by scripts/start-stack.sh: choose iptables-legacy, disable bridge netfilter for bridged traffic, then add explicit ACCEPT and MASQUERADE rules for the SafePay subnet. The script was run twice; the explicit 172.20.0.0/16 rules remained single instances and all core services became healthy each time.

## Symptoms and cause

The original network configuration hard-coded 172.18.0.0/16, already present in Docker's address space. That caused Compose network creation to fail before services could start. During the earlier WSL2 connectivity incident, containers could also resolve each other by service name while Redis TCP traffic timed out. Investigation recorded bridge-nf-call-iptables=1 and the iptables-nft backend as contributing to dropped intra-bridge traffic.

## Resolution

1. Changed the Compose network and startup-script subnet to 172.20.0.0/16. The active network is safepay_safepay_default with gateway 172.20.0.1.
2. scripts/start-stack.sh switches iptables and ip6tables to their legacy alternatives and sets net.bridge.bridge-nf-call-iptables=0 (also disables the IPv6 bridge-netfilter setting).
3. The startup script checks before inserting its ACCEPT rules in DOCKER-INTERNAL, DOCKER-USER, and FORWARD, and checks before adding the POSTROUTING MASQUERADE rule. A second full script run succeeded. Afterward each explicit ACCEPT rule and the explicit MASQUERADE rule for 172.20.0.0/16 appeared once.
4. The Compose observability overlay now attaches Prometheus and Grafana to the actual generated network name, safepay_safepay_default.

## Observability verification

Prometheus and Grafana started alongside Redis, checkout-gateway, ledger-service, and worker-queue. Prometheus targets were UP for checkout-gateway:8000, ledger-service:8001, and worker-queue:8002. The four rules in observability/alerts.yml loaded with health: ok.

A short burst of six checkout requests followed each fault configuration:

| Drill | Configuration | Gateway results |
|---|---|---|
| Delay | delay_ms=1200, no injected errors | 6 returned 409 (request_in_progress) within the gateway deadline |
| Pre-commit errors | error_rate=0.5, error_mode=before_commit | 6 returned 200 after gateway retries |
| Lost acknowledgements | error_rate=0.5, error_mode=after_commit | 6 returned 200 after retries/replays |

Faults were reset to delay_ms=0, error_rate=0.0, and error_mode=before_commit after the drills.

Direct /metrics samples after the drills included:

- ledger_charge_outcomes_total: committed=18, in_progress=12, injected_error=5, replayed=2 (cumulative process counters at collection time).
- Ledger http_request_duration_seconds_count for route /charge was 35, with sum 7.2714 seconds; the histogram included observations above 1 second from the delay drill.
- Gateway http_request_duration_seconds_count for route /checkout was 18, with sum 6.2305 seconds.

Prometheus queries returned the same ledger outcome counters and histogram counts, confirming the metrics were scraped and queryable.

Grafana initially exited because its optional pie-chart plugin download timed out during startup. The dashboard does not require that plugin, so GF_INSTALL_PLUGINS was removed from the overlay; Grafana then passed its health check and /api/health returned database=ok.

## Idempotency and final checks

The Phase 1 smoke test passed all six checks after the observability and fault drills:

- Happy path and cached replay.
- Reusing a key with a different request body returns 422.
- Missing idempotency key returns 400.
- Thirty concurrent requests with the same key produce one ledger entry.
- Timeout followed by retry still produces one ledger entry.
- An after-commit lost acknowledgement is retried without duplicating the ledger entry.

All four core services and both observability services were running; the core services were healthy. Phase 1 application files under services/ were not changed for this work.

## Recurrence notes

Docker network allocations can vary by host and over time. Keep the SafePay subnet consistent across Compose and the startup script, and inspect existing Docker networks before changing it. The sysctl and firewall settings are runtime state and may need reapplication after WSL or Docker restarts; the startup script applies them on each run.
