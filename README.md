# safepay

safepay: a payment reliability lab for practising SRE (idempotency, retries, load shedding, SLOs, failure drills). Synthetic, no real money.

## Architecture

```text
client ──► checkout-gateway :8000 ──► ledger-service :8001 ──► Redis :6379 ◄── worker-queue :8002
           (timeouts, retries,     (idempotency, faults,     (idempotency records, ledger entries,
            X-Request-ID)          atomic commit + outbox)   task queue)
                               └─ Prometheus :9090 ──► Grafana :3000
```

| Component | Role |
|---|---|
| checkout-gateway | Public checkout API; stateless, owns timeouts/retries/correlation IDs |
| ledger-service | Payment processor with Redis-backed idempotency + fault injection |
| worker-queue | Settlement/notification task consumer (transactional outbox) |
| Redis | Idempotency locks + results + ledger entries |

Six containers run under Docker Compose: `checkout-gateway`, `ledger-service`, `worker-queue`, `redis`, `prometheus`, `grafana`.

## Status

| Item | State | Notes |
|---|---|---|
| Services, idempotency, fault injection | Done | Tested with `scripts/smoke.py` and `scripts/fault_matrix.py` in Docker Compose |
| Docker Compose + Prometheus + Grafana | Done | |
| Kubernetes manifests (k8s/) | Done | Deployed to a k3s cluster on VMware VMs; runs single-node because the worker node's container runtime is faulty (worker cordoned) |
| SLO document and burn-rate alert rules | Done | Rules pass `promtool` check; not yet running in the cluster |
| Prometheus and Grafana on Kubernetes | Not started | |
| CI (GitHub Actions: py_compile, tests, Trivy, GHCR) | Not started | |
| Failure drills with measured recovery times and postmortems | Not started | |
| GitOps (Argo CD) and Terraform (OCI) | Not started | |

## Quick start

### Docker Compose

```bash
docker compose up -d --build
docker compose ps          # expect 6 healthy containers
python3 scripts/smoke.py
```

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
sudo k3s ctr images import /tmp/safepay-images.tar
```

Apply the manifests:

```bash
kubectl apply -k k8s/
```

Verify with the checkout curl test using NodePort 30080:

```bash
curl -s -X POST http://<node-ip>:30080/checkout \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: test-key-1' \
  -d '{"order_id":"o-1","merchant_id":"m-1","amount_minor":49900,"currency":"INR"}'
```

Expected results: first call returns `200` with a `charge_id`; sending the same `Idempotency-Key` again returns the same `charge_id` with the `Idempotent-Replay: true` header.

## What I verified

Only things actually run:

- Checkout and idempotent replay on k3s through NodePort 30080
- `/metrics` reachable
- `promtool` rule checks passed (4 and 28 rules)

## Reliability design

See [`docs/DESIGN.md`](docs/DESIGN.md) for the full design. In brief:

- Idempotency keys with a token-checked lock — [`docs/DESIGN.md`](docs/DESIGN.md)
- Atomic commit + outbox — [`docs/DESIGN.md`](docs/DESIGN.md)
- Deadlines and jittered retries — [`docs/DESIGN.md`](docs/DESIGN.md)
- Load shedding — [`docs/DESIGN.md`](docs/DESIGN.md)
- Reliable queue — [`docs/DESIGN.md`](docs/DESIGN.md)
- Per-pod fault injection — [`docs/DESIGN.md`](docs/DESIGN.md)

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
