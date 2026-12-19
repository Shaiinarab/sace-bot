#!/usr/bin/env python3
"""Deploy both SACE Workers with the Cloudflare token from .env — no secrets in shell history.

Usage (from the repo root):
    python3 scripts/deploy-cloudflare.py            # deploy sources worker + bot worker
    python3 scripts/deploy-cloudflare.py --dry-run   # validate config, call nothing

The CI workflow uses repository secrets instead; this script is the local path.
It never prints a token, a secret value, or a webhook URL containing one.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from sacebot.config import _read_env_file  # noqa: E402 — stdlib-only shared parser

# Non-secret vars live in wrangler.toml [vars]; these are Worker secrets.
SECRET_KEYS = (
    "BALE_TOKEN",
    "TELEGRAM_TOKEN",
    "WEBHOOK_SECRET",
    "ADMIN_TOKEN",
    "ADMIN_IDS",
    "ANNOUNCE_CHAT_ID",
    "BALE_CHAT_ID",
    "TELEGRAM_CHAT_ID",
)
REQUIRED = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID")
WORKERS = (("worker", "sace-sources"), ("worker-bot", "sace-bot"))


def _wrangler(env: dict[str, str]) -> list[str]:
    npx = shutil.which("npx")
    if not npx:
        raise SystemExit("npx not found — install Node 22+ first")
    return [npx, "--yes", "wrangler"]


def _run(args: list[str], *, env: dict[str, str], stdin: str = "") -> int:
    result = subprocess.run(args, cwd=ROOT, env=env, input=stdin,
                            text=True, capture_output=True)
    # Print only stdout lines that cannot contain a credential. Wrangler does
    # not echo secret values on `secret put`, but never forward raw output.
    for line in (result.stdout or "").splitlines():
        if "secret" in line.lower():
            continue
        print(f"  {line}")
    if result.returncode:
        print(f"command failed ({result.returncode}): {args[0]} {args[-1]}", file=sys.stderr)
    return result.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="check config, make no changes")
    args = parser.parse_args(argv)

    values = _read_env_file(ROOT / ".env")
    # Environment wins over the file, exactly like Settings.load().
    missing = [key for key in REQUIRED if not (os.environ.get(key) or values.get(key))]
    if missing:
        print(f"missing in .env: {', '.join(missing)}", file=sys.stderr)
        return 2

    env = os.environ.copy()
    env.update({key: values[key] for key in REQUIRED if not env.get(key)})
    cli = _wrangler(env)

    for directory, name in WORKERS:
        config = ROOT / directory / "wrangler.toml"
        if not config.exists():
            print(f"missing {directory}/wrangler.toml", file=sys.stderr)
            return 2
        print(f"[{name}] config ok: {directory}/wrangler.toml")
        if args.dry_run:
            continue
        if _run(cli + ["deploy", "--config", str(config.relative_to(ROOT))], env=env):
            return 1

    if args.dry_run:
        print("dry run: no deploy, no secrets written")
        return 0

    # Secrets belong to the bot worker only. Set them after the deploy so a
    # failed deploy never leaves a half-configured worker behind.
    for key in SECRET_KEYS:
        value = os.environ.get(key) or values.get(key, "")
        if not value:
            print(f"[{key}] not set locally — skipped")
            continue
        code = _run(cli + ["secret", "put", key, "--config", "worker-bot/wrangler.toml"],
                    env=env, stdin=value)
        if code:
            print(f"could not set {key}", file=sys.stderr)
            return 1
        print(f"[{key}] set")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
