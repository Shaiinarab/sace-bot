#!/usr/bin/env bash
# Stage 3 — dedicated cloud (any VPS with Docker, or plain systemd).
# Default: run as a container with the poller. Set SACE_COMMAND=webhook
# in .env to run the HTTPS webhook server instead.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker not found. On a plain VPS use scripts/setup-mint.sh instead."
  exit 1
fi

docker compose -f deploy/docker-compose.yml up -d --build
echo "Container up. Logs: docker compose -f deploy/docker-compose.yml logs -f"
echo "Webhook mode: add SACE_COMMAND=webhook to .env, then set WEBHOOK_BASE_URL and run:"
echo "  PYTHONPATH=src python3 -m sacebot setwebhook --url https://your.domain/webhook/bale"
