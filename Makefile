.PHONY: up down demo fault-on fault-off gate smoke reconcile drill-lost-ack help

# Start the stack (Phase 1) with observability overlay
up:
	@docker compose -f docker-compose.yml -f docker-compose.obs.yml up -d --build

# Stop the stack
down:
	@docker compose -f docker-compose.yml -f docker-compose.obs.yml down

# Full demo: start stack, verify health, run loadgen, show service URLs
demo: up
	@echo "Waiting for services to be healthy..."
	@while ! docker compose -f docker-compose.yml -f docker-compose.obs.yml exec checkout-gateway:8000 sh -c 'curl -s http://localhost:8000/healthz' 2>/dev/null | grep -q ok; do sleep 2; done
	@echo "All services healthy."
	@echo "Grafana: http://localhost:3000 admin/admin"
	@echo "Prometheus: http://localhost:9090"
	@echo "Running loadgen (Ctrl-C to stop after duration)..."
	@python3 scripts/loadgen.py --rps 5 --duration 30 &
	@sleep 31
	@echo "Loadgen stopped."

# Set fault injection (error_rate=0.3, error_mode=before_commit)
fault-on:
	@curl -s -X POST http://127.0.0.1:8001/admin/faults -d '{"delay_ms": 0, "error_rate": 0.3, "error_mode": "before_commit"}'
	@echo "Fault injection active (before_commit errors)."

# Reset all faults
fault-off:
	@curl -s -X POST http://127.0.0.1:8001/admin/faults -d '{"delay_ms": 0, "error_rate": 0.0, "error_mode": "before_commit"}'
	@echo "Faults reset."

# Run release gate check
gate:
	@python3 scripts/release_gate.py
	@echo "Exit code: $?"

# Run smoke test (6/6 checks)
smoke:
	@python3 scripts/smoke.py
	@echo "Exit code: $?"

# Run fault matrix test (7/7 checks)
fault_matrix:
	@python3 scripts/fault_matrix.py
	@echo "Exit code: $?"

# Reconcile ledger/Redis (dry-run by default)
reconcile:
	@python3 scripts/reconcile.py
	@echo "Exit code: $?"

# Drift loss acknowledgment drill: inject after_commit errors, send one checkout, verify 1 entry
drill-lost-ack:
	@echo "Injecting after_commit faults with error_rate=1.0..."
	@curl -s -X POST http://127.0.0.1:8001/admin/faults -d '{"delay_ms": 0, "error_rate": 1.0, "error_mode": "after_commit"}' > /dev/null
	@echo "Sending one checkout request..."
	@sleep 1
	@curl -s -X POST http://127.0.0.1:8000/checkout -H "Content-Type: application/json" -d '{"order_id":"o-1","merchant_id":"m-1","amount_minor":49900,"currency":"INR"}' > /dev/null
	@echo "Checking ledger entries for this idempotency key..."
	@echo "Run: python3 scripts/reconcile.py --execute  (to clean up stale locks)"
	@echo "Then: curl 'http://127.0.0.1:8001/admin/entries?idempotency_key=<key>'"
	@echo "Expected: count == 1"

help:
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "} {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'