#!/usr/bin/env bash
# Start the SafePay SRE lab stack reproducibly on WSL2.
# Run from PowerShell:  wsl -u root /home/shelkeaditya/safepay/scripts/start-stack.sh
# Or from WSL bash:     sudo /home/shelkeaditya/safepay/scripts/start-stack.sh
set -euo pipefail
COMPOSE_FILE="${1:-/home/shelkeaditya/safepay/docker-compose.yml}"
BRIDGE_SUBNET="172.20.0.0/16"

echo "==> [1/5] Ensuring iptables-legacy backend..."
if command -v update-alternatives >/dev/null 2>&1; then
  update-alternatives --set iptables /usr/sbin/iptables-legacy 2>/dev/null || true
  update-alternatives --set ip6tables /usr/sbin/ip6tables-legacy 2>/dev/null || true
fi

echo "==> [2/5] Disabling bridge-nf-call-iptables (WSL2 bridged traffic workaround)..."
sysctl -w net.bridge.bridge-nf-call-iptables=0 >/dev/null 2>&1 || true
sysctl -w net.bridge.bridge-nf-call-ip6tables=0 >/dev/null 2>&1 || true

echo "==> [3/5] Bringing up the stack..."
cd "$(dirname "$COMPOSE_FILE")"
docker compose down --remove-orphans 2>/dev/null || true
docker compose -f "$COMPOSE_FILE" up -d --build

echo "==> [4/5] Installing iptables rules for intra-bridge connectivity (idempotent)..."
iptables -C DOCKER-INTERNAL -s "${BRIDGE_SUBNET}" -d "${BRIDGE_SUBNET}" -j ACCEPT 2>/dev/null \
  || iptables -I DOCKER-INTERNAL -s "${BRIDGE_SUBNET}" -d "${BRIDGE_SUBNET}" -j ACCEPT 2>/dev/null || true
iptables -C DOCKER-USER -s "${BRIDGE_SUBNET}" -d "${BRIDGE_SUBNET}" -j ACCEPT 2>/dev/null \
  || iptables -I DOCKER-USER -s "${BRIDGE_SUBNET}" -d "${BRIDGE_SUBNET}" -j ACCEPT 2>/dev/null || true
iptables -C FORWARD -s "${BRIDGE_SUBNET}" -d "${BRIDGE_SUBNET}" -j ACCEPT 2>/dev/null \
  || iptables -I FORWARD -s "${BRIDGE_SUBNET}" -d "${BRIDGE_SUBNET}" -j ACCEPT 2>/dev/null || true
iptables -t nat -C POSTROUTING -s "${BRIDGE_SUBNET}" -j MASQUERADE 2>/dev/null \
  || iptables -t nat -A POSTROUTING -s "${BRIDGE_SUBNET}" -j MASQUERADE 2>/dev/null || true

echo "==> [5/5] Waiting for all services to become healthy..."
for tries in $(seq 1 30); do
  UNHEALTHY=$(docker compose -f "$COMPOSE_FILE" ps --filter "status=unhealthy" --filter "status=created" --quiet 2>/dev/null || true)
  NOT_RUNNING=$(docker compose -f "$COMPOSE_FILE" ps --filter "status=running" --quiet 2>/dev/null | wc -l)
  TOTAL=$(docker compose -f "$COMPOSE_FILE" ps --quiet 2>/dev/null | wc -l)
  if [[ -z "$UNHEALTHY" ]] && [[ "$TOTAL" -ge 4 ]] && [[ "$NOT_RUNNING" -ge 4 ]]; then
    break
  fi
  echo "   waiting... ($tries/30) running=$NOT_RUNNING/$TOTAL unhealthy=$(echo "$UNHEALTHY" | wc -l)"
  sleep 5
done
echo ""
docker compose -f "$COMPOSE_FILE" ps
echo ""
echo "Done. Run:  python3 scripts/smoke.py"
