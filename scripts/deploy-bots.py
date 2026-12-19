#!/usr/bin/env python3
"""Deploy the two separate SACE bot Workers (Telegram and Bale) with the
Cloudflare credentials from .env — no secret value in shell history or output.

Usage (from the repo root):
    python3 scripts/deploy-bots.py            # deploy both bots
    python3 scripts/deploy-bots.py --dry-run  # bundle only, upload nothing
    python3 scripts/deploy-bots.py telegram   # deploy just one bot

Each Worker gets its own KV namespace, its own wrangler.toml and only its own
messenger token/chat id. The older multi-adapter worker-bot is left untouched
until the two single-bot Workers are verified.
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

# Cloudflare credential variable pairs, in order of preference. The current
# account uses the _V2 pair; the old token belongs to a deactivated account.
CREDENTIAL_PAIRS = (
    ("CLOUDFLARE_API_TOKEN_V2", "CLOUDFLARE_ACCOUNT_ID_V2"),
    ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"),
)

BOTS = {
    "telegram": {
        "directory": "bots/telegram",
        "secrets": ("TELEGRAM_TOKEN", "WEBHOOK_SECRET", "ADMIN_TOKEN", "TELEGRAM_ADMIN_IDS", "TELEGRAM_CHAT_ID"),
    },
    "bale": {
        "directory": "bots/bale",
        "secrets": ("BALE_TOKEN", "WEBHOOK_SECRET", "ADMIN_TOKEN", "BALE_ADMIN_IDS", "BALE_CHAT_ID"),
    },
}
SECRET_ALIASES = {
    "TELEGRAM_ADMIN_IDS": "ADMIN_IDS",
    "BALE_ADMIN_IDS": "ADMIN_IDS",
}


def credentials(values: dict[str, str]) -> tuple[str, str]:
    for token_key, account_key in CREDENTIAL_PAIRS:
        token = os.environ.get(token_key) or values.get(token_key)
        account = os.environ.get(account_key) or values.get(account_key)
        if token and account:
            return token, account
    raise SystemExit("missing Cloudflare credentials in .env (CLOUDFLARE_API_TOKEN_V2 + CLOUDFLARE_ACCOUNT_ID_V2)")


def _wrangler(env: dict[str, str]) -> list[str]:
    cached = sorted(Path.home().glob(".npm/_npx/*/node_modules/.bin/wrangler"))
    if cached:
        return [str(cached[-1])]
    npx = shutil.which("npx")
    if not npx:
        raise SystemExit("wrangler not found — install Node 22+ / wrangler first")
    return [npx, "--yes", "wrangler"]


def _run(args: list[str], *, env: dict[str, str], stdin: str = "", raw: bool = False) -> subprocess.CompletedProcess:
    result = subprocess.run(args, cwd=ROOT, env=env, input=stdin, text=True, capture_output=True)
    if result.returncode:
        # Never echo raw output on failure: it could contain a route/token.
        print(f"command failed ({result.returncode}): {' '.join(args[:2])}", file=sys.stderr)
        for line in (result.stderr or "").splitlines()[-6:]:
            if any(word in line.lower() for word in ("token", "secret", "authorization")):
                continue
            print(f"  {line}", file=sys.stderr)
    elif not raw:
        for line in (result.stdout or "").splitlines():
            if "secret" in line.lower():
                continue
            print(f"  {line}")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="bundle only, upload nothing")
    parser.add_argument("--skip-secrets", action="store_true", help="deploy code only; keep the Worker's existing secrets")
    parser.add_argument("bots", nargs="*", choices=sorted(BOTS), help="bots to deploy (default: both)")
    args = parser.parse_args(argv)

    values = _read_env_file(ROOT / ".env")
    token, account = credentials(values)
    env = os.environ.copy()
    env["CLOUDFLARE_API_TOKEN"] = token
    env["CLOUDFLARE_ACCOUNT_ID"] = account
    # Wrangler (undici) ignores proxy vars unless NODE_USE_ENV_PROXY=1. The
    # Iran host sometimes cannot reach the Workers upload endpoint directly;
    # pass HTTPS_PROXY=http://127.0.0.1:10808 when that happens.
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or ""
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env.pop(key, None)
    if proxy:
        env["HTTP_PROXY"] = proxy
        env["HTTPS_PROXY"] = proxy
        env["NODE_USE_ENV_PROXY"] = "1"
    env["NO_PROXY"] = "127.0.0.1,localhost"
    cli = _wrangler(env)

    selected = args.bots or list(BOTS)
    for name in selected:
        bot = BOTS[name]
        config = ROOT / bot["directory"] / "wrangler.toml"
        if not config.exists():
            print(f"missing {bot['directory']}/wrangler.toml", file=sys.stderr)
            return 2
        print(f"[{name}] deploying {bot['directory']}")
        command = cli + ["deploy", "--config", str(config.relative_to(ROOT))]
        if args.dry_run:
            command.append("--dry-run")
        if _run(command, env=env).returncode:
            return 1
        if args.dry_run or args.skip_secrets:
            continue
        # Secrets after a successful deploy, so a failed deploy never leaves a
        # half-configured worker behind.
        for source_key in bot["secrets"]:
            value = os.environ.get(source_key) or values.get(source_key, "")
            target_key = SECRET_ALIASES.get(source_key, source_key)
            if not value and target_key == "ADMIN_IDS":
                value = os.environ.get("ADMIN_IDS") or values.get("ADMIN_IDS", "")
            if not value:
                print(f"[{target_key}] not set locally — skipped")
                continue
            code = _run(cli + ["secret", "put", target_key, "--config", str(config.relative_to(ROOT))],
                        env=env, stdin=value)
            if code.returncode:
                print(f"could not set {target_key}", file=sys.stderr)
                return 1
            print(f"[{target_key}] set")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
