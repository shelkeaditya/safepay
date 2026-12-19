# safepay on k3s

Plain Kubernetes manifests (Kustomize, no Helm) targeting a 2-node k3s cluster with 4 GB RAM per node.

## Build the images

```bash
docker build -t safepay/checkout-gateway:dev ./services/checkout-gateway
docker build -t safepay/ledger-service:dev ./services/ledger-service
docker build -t safepay/worker-queue:dev ./services/worker-queue
```

## Import images into k3s

```bash
docker save safepay/checkout-gateway:dev safepay/ledger-service:dev safepay/worker-queue:dev | sudo k3s ctr images import -
```

## Apply

```bash
kubectl apply -k k8s/
```

## Verify

```bash
kubectl -n safepay get pods -o wide
```

## Notes

- The ledger `/admin` endpoints are intentionally NOT exposed outside the cluster: `checkout-gateway` is the only NodePort service (30080). `ledger-service`, `worker-queue`, and `redis` are ClusterIP/headless only, and NetworkPolicies restrict cross-pod traffic (gateway -> ledger on 8001, ledger + worker -> redis on 6379, Prometheus namespace -> worker on 8002).
- Redis runs as a 1-replica StatefulSet with a 1Gi PVC on the default `local-path` storage class and appendonly enabled.
- Resource requests are set at roughly half of the docker-compose limits (cpus/mem_limit) for each service.