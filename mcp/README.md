# sacebot MCP server (optional)

A zero-dependency stdio MCP server exposing four **read-only** tools:

| Tool | What it runs |
|---|---|
| `sacebot_doctor` | `sacebot doctor` — offline config + event check |
| `sacebot_check` | `sacebot check` — artifact drift / blackout gate |
| `worker_bot_test` | `npm test` in `worker-bot/` |
| `deploy_dry_run` | `deploy-cloudflare.py --dry-run` — config validation only |

No tool accepts a credential. Subprocess output is redacted against every
value in the repo's gitignored `.env` before it is returned, so a token that
leaks into a log line cannot reach an agent transcript.

## Register

Put this in `~/.agents/mcp.json` (the user-level file is loaded in headless
runs; a repo-local `.agents/mcp.json` is trust-gated and may be skipped):

```json
{
  "mcpServers": {
    "sacebot": {
      "command": "node",
      "args": ["/home/shai/personal/projects/projects/Uni/association/bot/sace-bot/mcp/server.mjs"]
    }
  }
}
```

Do **not** put tokens in this config — the server reads the repo `.env` itself
and never sends values back out.

## Smoke test

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' \
  | node mcp/server.mjs
```
