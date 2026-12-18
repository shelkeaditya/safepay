#!/usr/bin/env bash
# Stop the SafePay SRE lab stack cleanly.
# Run from PowerShell:  wsl -u root /home/shelkeaditya/safepay/scripts/stop-stack.sh
# Or from WSL bash:     sudo /home/shelkeaditya/safepay/scripts/stop-stack.sh
set -euo pipefail
COMPOSE_FILE="${1:-/home/shelkeaditya/safepay/docker-compose.yml}"
cd "$(dirname "$COMPOSE_FILE")"
docker compose down --remove-orphans
echo "Stopped."
