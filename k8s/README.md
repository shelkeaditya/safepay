# safepay on k3s

Plain Kubernetes manifests (Kustomize, no Helm) targeting a 2-node k3s cluster with 4 GB RAM per node.

## Build the images

```bash
docker build -t safepay/checkout-gateway:dev ./services/checkout-gateway
docker build -t safepay/ledger-service:dev ./services/ledger-service
docker build -t safepay/worker-queue:dev ./services/worker-queue
```

## Import images into k3s (both nodes)

Build the images on the machine that can reach the k3s nodes, then push the tar to
each node and import it locally:

```bash
# Build on the control plane (or any machine with Docker)
docker build -t safepay/checkout-gateway:dev ./services/checkout-gateway
docker build -t safepay/ledger-service:dev ./services/ledger-service
docker build -t safepay/worker-queue:dev ./services/worker-queue

# Save all images to a single tar
docker save -o safepay-images.tar safepay/checkout-gateway:dev safepay/ledger-service:dev safepay/worker-queue:dev

# Copy the tar to each k3s node (adjust hostnames/users as needed)
scp safepay-images.tar <control-plane-node>:/tmp/
scp safepay-images.tar <worker-node>:/tmp/

# Import on each node
ssh <control-plane-node> 'sudo k3s ctr images import /tmp/safepay-images.tar'
ssh <worker-node> 'sudo k3s ctr images import /tmp/safepay-images.tar'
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
- The `POST /admin/faults` endpoint on ledger-service sets **in-memory fault-injection flags on a single pod only**. In a multi-replica deployment, updating one pod does not affect the others. To target a specific pod directly (e.g. for a chaos drill on one replica), use `kubectl port-forward`:

```bash
kubectl -n safepay port-forward pod/ledger-service-<hash> 8001:8001
curl -s -X POST http://localhost:8001/admin/faults \
  -H 'Content-Type: application/json' -d '{"delay_ms":1500,"error_rate":0.3}'
```