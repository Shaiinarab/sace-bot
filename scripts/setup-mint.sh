#!/usr/bin/env bash
# Stage 1 — install a systemd --user service on Linux Mint.
# Idempotent: re-running rewrites the unit and restarts the service.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT_DIR="$HOME/.config/systemd/user"
UNIT="$UNIT_DIR/sace-bot.service"
mkdir -p "$UNIT_DIR"

cat > "$UNIT" <<UNIT_FILE
[Unit]
Description=SACE Telegram/Bale bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$ROOT
Environment=PYTHONPATH=$ROOT/src
ExecStart=/usr/bin/python3 -m sacebot poll
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
UNIT_FILE

systemctl --user daemon-reload
systemctl --user enable sace-bot.service
systemctl --user restart sace-bot.service
echo "Installed: $UNIT"
echo "To keep it running after logout: loginctl enable-linger \"\$USER\" (may need sudo)."
systemctl --user --no-pager status sace-bot.service || true
echo "Logs: journalctl --user -u sace-bot -f"
