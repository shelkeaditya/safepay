# Incident 001: WSL2 Docker Networking and SafePay Observability

Status: Resolved
Date: 2026-12-18
Severity: P1 (lab)

## Summary
SafePay initially selected Docker subnet 172.18.0.0/16, which overlapped a Docker network already allocated on the host. Compose could not create its project network (invalid pool request: Pool overlaps with other one on this address space). The subnet was changed to 172.20.0.0/16, and scripts/start-stack.sh applies a WSL bridge networking workaround: choose iptables-legacy, disable bridge netfilter for bridged traffic, then add explicit ACCEPT and MASQUERADE rules for the SafePay subnet.

## Impact
- Compose network creation failed before services could start
- Containers could resolve each other by service name but Redis TCP traffic timed out
- Core SafePay services and Phase 2 telemetry (Prometheus, Grafana) were affected

## Timeline
- 2026-12-18: Incident occurred; subnet 172.18.0.0/16 overlapped host Docker address space
- Specific detection and resolution times unknown

## Detection
Detected during initial stack bring-up when Compose could not create the project network. Specific detection time unknown; no monitoring alert.

## Root cause
The Compose network and startup script hard-coded subnet 172.18.0.0/16, already present in Docker's address space. Contributing factors: bridge-nf-call-iptables=1 and the iptables-nft backend dropped intra-bridge traffic.

## Resolution
1. Changed the Compose network and startup-script subnet to 172.20.0.0/16. Active network is safepay_safepay_default with gateway 172.20.0.1.
2. scripts/start-stack.sh switches iptables and ip6tables to legacy alternatives and sets net.bridge.bridge-nf-call-iptables=0 (also disables IPv6 bridge-netfilter).
3. The startup script checks before inserting ACCEPT rules in DOCKER-INTERNAL, DOCKER-USER, and FORWARD, and before adding the POSTROUTING MASQUERADE rule. A second full script run succeeded with each rule appearing once.
4. Compose observability overlay attaches Prometheus and Grafana to the actual generated network name, safepay_safepay_default.

## What went well
- The startup script was run twice successfully; explicit ACCEPT and MASQUERADE rules for 172.20.0.0/16 remained single instances
- All core services became healthy after the fix
- Prometheus targets were UP for checkout-gateway:8000, ledger-service:8001, and worker-queue:8002
- The four rules in observability/alerts.yml loaded with health: ok
- Phase 1 smoke test passed all six checks after the fix

## What went poorly
- Wrong subnet (172.18.0.0/16) initially chosen, overlapping an existing Docker network
- bridge-nf-call-iptables=1 and iptables-nft backend contributed to dropped intra-bridge traffic
- Grafana initially exited because its optional pie-chart plugin download timed out during startup (plugin not required; GF_INSTALL_PLUGINS removed)

## Action items

| ID | Action | Owner | Status |
|---|---|---|---|
| A1 | Keep SafePay subnet consistent across Compose and startup script; inspect existing Docker networks before changing it | me | Not started |
| A2 | Reapply sysctl and firewall settings after WSL or Docker restarts (startup script applies them on each run) | me | Not started |
