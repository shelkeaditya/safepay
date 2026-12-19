# Incident 003: Worker node container runtime failure

Status: Open (mitigated)
Date: 2026-12-19
Severity: P2 (lab)

## Summary
The k3s worker node's container runtime is faulty. The kube-system pod svclb-traefik on k3s-worker has been in CrashLoopBackOff since the cluster was built, and the worker node is cordoned, so the cluster runs single-node on the control plane only.

## Impact
- Worker node (k3s-worker) is cordoned; no pods scheduled on it
- Cluster runs single-node on k3s-server only
- svclb-traefik on k3s-worker in CrashLoopBackOff (restart count 38 to 77 over the day)
- Reduced capacity and no redundancy for the safepay workload

## Timeline
- Cluster built on two-node k3s on VMware Workstation (Debian 13): k3s-server and k3s-worker
- svclb-traefik on k3s-worker in CrashLoopBackOff since cluster was built (restart count 38 to 77 over the day)
- Worker node cordoned due to faulty container runtime; date unknown

## Detection
Detected by observing kube-system pod svclb-traefik on k3s-worker in CrashLoopBackOff and the worker node being cordoned. Detection method unknown.

## Root cause
The worker node's container runtime is faulty. Specific cause unknown.

## Resolution
Mitigated by running single-node on k3s-server. Worker node remains cordoned. No full resolution yet.

## What went well
- Control plane node remains healthy and serves the safepay workload
- k3s-worker is cordoned, preventing new pods from landing on a broken node

## What went poorly
- Worker node container runtime faulty since cluster build
- No redundancy; single point of failure on k3s-server
- Root cause not yet identified

## Action items

| ID | Action | Owner | Status |
|---|---|---|---|
| A1 | Investigate and repair k3s-worker container runtime | me | Not started |
| A2 | Uncordon k3s-worker after restore and verify pod scheduling | me | Not started |
