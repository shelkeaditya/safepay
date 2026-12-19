# safepay

safepay: a payment reliability lab for practising SRE (idempotency, retries, load shedding, SLOs, failure drills). Synthetic, no real money.

## Architecture

### Infrastructure

<div align="center">
<table>
<tr><td>
<pre>
┌─ Laptop (Windows, 16 GB RAM) ──────────────────────────────────────────────┐
│ ┌─ VMware Workstation ───────────────────────────────────────────────────┐ │
│ │ ┌─ k3s-server ─────────────────┐      ┌─ k3s-worker (cordoned) ──────┐ │ │
│ │ │ Debian 13, 2 vCPU, 4 GB      │      │ Debian 13, 2 vCPU, 4 GB      │ │ │
│ │ │ Control plane: API server,   │      │ k3s agent + containerd       │ │ │
│ │ │   scheduler, datastore       │ 6443 │ Runtime faulty:              │ │ │
│ │ │ Traefik, CoreDNS, metrics    │◄────►│   see incident 003           │ │ │
│ │ │ Docker, kubectl, Ansible     │      │                              │ │ │
│ │ │ Runs all safepay pods now    │      │                              │ │ │
│ │ └──────────────────────────────┘      └──────────────────────────────┘ │ │
│ └────────────────────────────────────────────────────────────────────────┘ │
└────────────────────────────────────────────────────────────────────────────┘
                                       │ bridged network (DHCP)
                               ┌───────────────┐
                               │  Home router  │
                               └───────────────┘
</pre>
</td></tr>
</table>
</div>

Both VMs run on one laptop and form a two-node k3s cluster, installed with Ansible. The worker is currently cordoned because its container runtime fails (incident 003), so all pods run on the server. Details are in "Lab environment" below.

### Application

<div align="center">
<table>
<tr><td>
<pre>
 curl or browser
        │ NodePort 30080
        ▼
┌─ Namespace safepay ─────────────────────────────────────────────────────┐
│                                                                         │
│  ┌──────────────────┐   ┌──────────────────┐   ┌──────────────────┐     │
│  │ checkout-gateway │──►│ ledger-service   │   │ worker-queue     │     │
│  │ 2 replicas :8000 │   │ 2 replicas :8001 │   │ 1 replica  :8002 │     │
│  └──────────────────┘   └────────┬─────────┘   └────────┬─────────┘     │
│                                  │ claim key,           │ dequeue       │
│                                  │ commit, enqueue      │ tasks         │
│                                  ▼                      ▼               │
│                      ┌────────────────────────────────────────┐         │
│                      │ Redis (StatefulSet, 1 Gi volume)       │         │
│                      └────────────────────────────────────────┘         │
│                                                                         │
└─────────────────────────────────────────────────────────────────────────┘
 Prometheus + Grafana scrape /metrics (Docker Compose only for now)
</pre>
</td></tr>
</table>
</div>

A checkout request enters through the gateway, which calls the ledger. The ledger claims the idempotency key in Redis, commits the charge and queues two follow-up tasks in one transaction. The worker processes those tasks. NetworkPolicies deny all ingress by default: the ledger accepts only the gateway, and Redis accepts only the ledger and the worker.

| Component | Role |
|---|---|
| checkout-gateway | Public checkout API; stateless, owns timeouts/retries/correlation IDs |
| ledger-service | Payment processor with Redis-backed idempotency + fault injection |
| worker-queue | Settlement/notification task consumer (transactional outbox) |
| Redis | Idempotency locks + results + ledger entries |

Docker Compose runs 6 containers: the 4 above (`checkout-gateway`, `ledger-service`, `worker-queue`, `redis`) plus `prometheus` and `grafana` from the observability overlay (`docker-compose.obs.yml`). The base `docker-compose.yml` alone starts only the 4 core containers.

## Status

| Item | State | Notes |
|---|---|---|
| Services, idempotency, fault injection | Done | `scripts/smoke.py` and `scripts/fault_matrix.py` passed in Docker Compose before commit `b1fdc67`; a re-run after that commit is still needed |
| Docker Compose + Prometheus + Grafana | Done | |
| Kubernetes manifests (k8s/) | Done | Deployed to a k3s cluster on VMware VMs; runs single-node because the worker node's container runtime is faulty (worker cordoned) |
| SLO document and burn-rate alert rules | Done | Rules pass `promtool` check; not yet running in the cluster |
| Prometheus and Grafana on Kubernetes | Not started | |
| CI (GitHub Actions: py_compile, tests, Trivy, GHCR) | Not started | |
| Failure drills with measured recovery times and postmortems | Not started | |
| GitOps (Argo CD) and Terraform (OCI) | Not started | |

## Lab environment (k3s on VMware)

The Kubernetes deployment runs on a two-node k3s cluster built from two VMware Workstation VMs on one laptop (16 GB RAM).

| VM | Specs | Role |
|---|---|---|
| `k3s-server` | Debian 13, 2 vCPU, 4 GB RAM, 20 GB disk | k3s control plane (API server, scheduler, datastore); also runs Docker (image builds), `kubectl` and Ansible |
| `k3s-worker` | Debian 13, 2 vCPU, 4 GB RAM, 20 GB disk | k3s agent that runs workloads. **Currently cordoned** because its container runtime fails (incident 003) |

- **Network:** bridged adapters, so both VMs get addresses from the home router by DHCP and can reach each other. The addresses can change, so check `ip -4 addr` after a reboot.
- **Provisioning:** k3s is installed on both VMs with an Ansible playbook (`k3s.yml`) run from `k3s-server` over SSH, using an inventory with one `[server]` and one `[worker]` host. The playbook downloads the k3s installer, installs the server, reads the join token, and joins the worker. The playbook is not in this repository yet.
- **Built-in k3s components used:** Traefik (not used yet), CoreDNS, metrics-server and the local-path storage provisioner (Redis uses it for its volume).
- **Shutdown order:** run `sudo poweroff` on the worker first, then the server. Unclean shutdowns are a suspected contributor to the worker's runtime problem.
- **Limits:** one control plane, so no high availability; with the worker cordoned, all pods run on the server.

## Quick start

### Docker Compose

```bash
docker compose -f docker-compose.yml -f docker-compose.obs.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.obs.yml ps   # expect 6 healthy containers
pip install httpx
python3 scripts/smoke.py
```

On WSL2, `./scripts/start-stack.sh` applies the networking workaround described in incident 001. Grafana: `http://localhost:3000`, Prometheus: `http://localhost:9090`.

### Kubernetes (k3s)

Build the three images:

```bash
docker build -t safepay/checkout-gateway:dev ./services/checkout-gateway
docker build -t safepay/ledger-service:dev ./services/ledger-service
docker build -t safepay/worker-queue:dev ./services/worker-queue
```

Save and import the images on every node that runs pods:

```bash
docker save -o safepay-images.tar safepay/checkout-gateway:dev safepay/ledger-service:dev safepay/worker-queue:dev
# copy safepay-images.tar to each node, then on each node:
sudo k3s ctr images import safepay-images.tar
```

Apply the manifests:

```bash
kubectl apply -k k8s/
```

Verify with the checkout curl test using NodePort 30080:

```bash
curl -i -X POST http://<node-ip>:30080/checkout \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: test-key-1' \
  -d '{"order_id":"o-1","merchant_id":"m-1","amount_minor":49900,"currency":"INR"}'
```

Expected results: the first call returns `200` with a `charge_id`; sending the same `Idempotency-Key` again returns the same `charge_id` with the `Idempotent-Replay: true` header.

## What I verified

Only things actually run:

- Checkout and idempotent replay on k3s through NodePort 30080
- `/metrics` reachable on the gateway
- `promtool` rule checks passed (4 and 28 rules)

Not yet re-run after commit `b1fdc67` (the fix for incident 002): `scripts/smoke.py` and `scripts/fault_matrix.py`.

## Reliability design

Full details, the API contract and the tuning knobs are in [`docs/DESIGN.md`](docs/DESIGN.md). In brief:

- **Idempotency keys with a token-checked lock:** a client key is claimed with `SET NX`; a lock is released only by its owner, so a slow request cannot delete a newer owner's lock.
- **Atomic commit with an outbox:** the ledger entry, follow-up tasks and the completed record are written in one Redis transaction.
- **Deadlines and jittered retries:** a per-attempt timeout, a total deadline and capped retries with full jitter limit retry storms.
- **Load shedding:** the ledger returns 503 with `Retry-After` when the task queue is too deep.
- **Reliable queue:** tasks move to a processing list and are removed only after success.
- **Per-pod fault injection:** delay, error rate and error mode (including a lost acknowledgement) can be changed at runtime on a single pod.

## SLOs

Two SLOs for `POST /checkout`, defined in [`docs/SLO.md`](docs/SLO.md):

- **Availability:** 99.5% of non-4xx `POST /checkout` requests return non-5xx over a 28-day rolling window.
- **Latency:** 95% of `POST /checkout` requests complete in under 500 ms over a 28-day rolling window.

Burn-rate alert rules (fast/slow burn) are in `observability/slo-rules.yml` and pass `promtool` check.

## Incidents and lessons

Postmortems:

- [`incidents/001-wsl2-bridge-redis-timeout.md`](incidents/001-wsl2-bridge-redis-timeout.md) — WSL2 Docker networking overlap and observability setup
- [`incidents/002-ledger-syntax-error-regression.md`](incidents/002-ledger-syntax-error-regression.md) — commit 93c0494 ledger syntax error, lock release removed on shed, gateway /metrics route removed
- [`incidents/003-worker-node-container-runtime-failure.md`](incidents/003-worker-node-container-runtime-failure.md) — k3s worker node container runtime faulty, node cordoned
- [`incidents/004-control-plane-stopped-by-killall-on-wrong-host.md`](incidents/004-control-plane-stopped-by-killall-on-wrong-host.md) — control plane stopped by killall on wrong host

See [`docs/GAPS.md`](docs/GAPS.md) for the known-gaps register.

Lesson: commit `93c0494` ("flow") reached the cluster with a syntax error in the ledger, the lock release removed on shed, and the gateway `/metrics` route removed — an argument for CI that compiles code and validates routes on every push.

## Repository map

| Path | Contents |
|---|---|
| `services/` | Service source (checkout-gateway, ledger-service, worker-queue) |
| `scripts/` | smoke.py, fault_matrix.py, loadgen.py, reconcile.py, release_gate.py, start-stack.sh, stop-stack.sh |
| `docs/` | DESIGN.md, SLO.md, GAPS.md |
| `k8s/` | Kustomize manifests for k3s |
| `observability/` | Prometheus config, alert rules, SLO rules, Grafana dashboards |
| `runbooks/` | Alert runbooks |
| `incidents/` | Incident postmortems |

See [`CLAUDE.md`](CLAUDE.md) for guidance AI assistants should follow when working in this repo.

## Limitations

- Lab only, not for production or real money.
- Single Redis instance.
- One control plane.
- `/admin` endpoints are unauthenticated (lab only; never expose outside the cluster).
- Fault-injection flags are per pod.
