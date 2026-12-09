#!/usr/bin/env bash
# Stage 2 — Android / Termux. No pip, no compilation: stdlib Python only.
# Keeps the poller in a tmux session and takes a wake lock so Android
# does not suspend the process. Run `termux-wake-unlock` when done.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if command -v pkg >/dev/null 2>&1; then
  echo "Installing python + tmux if needed (no pip packages required)..."
  pkg install -y python tmux >/dev/null || true
fi
if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock && echo "Wake lock acquired."
fi
if ! command -v tmux >/dev/null 2>&1; then
  echo "tmux missing — run manually: cd $ROOT && PYTHONPATH=$ROOT/src python3 -m sacebot poll"
  exit 1
fi

if tmux has-session -t sace 2>/dev/null; then
  echo "Session 'sace' already running. Attach with: tmux attach -t sace"
else
  tmux new-session -d -s sace -c "$ROOT" \
    "PYTHONPATH='$ROOT/src' python3 -m sacebot poll; exec bash"
  echo "Started session 'sace'. Attach: tmux attach -t sace"
fi

echo "Optional hourly digest (install cronie first: pkg install cronie):"
echo "  0 * * * * cd '$ROOT' && PYTHONPATH='$ROOT/src' python3 -m sacebot once >> state/cron.log 2>&1"
