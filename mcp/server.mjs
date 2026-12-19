#!/usr/bin/env node
/**
 * Minimal zero-dependency MCP stdio server for sace-bot.
 *
 * Read-only by design: doctor, check, worker tests and a deploy dry-run.
 * It never takes a token as an argument and never prints one — every line of
 * subprocess output is redacted against the values in the repo's .env first.
 *
 * Register in ~/.agents/mcp.json as a stdio command:
 *   node /home/shai/personal/projects/projects/Uni/association/sace-bot/mcp/server.mjs
 */
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const HERE = dirname(fileURLToPath(import.meta.url));
const BOT = resolve(HERE, "..");

const TOOLS = [
  {
    name: "sacebot_doctor",
    description: "Offline sace-bot configuration and event check (no token, no network).",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
    command: ["python3", "-m", "sacebot", "doctor"],
    cwd: BOT,
    pythonpath: true,
  },
  {
    name: "sacebot_check",
    description: "Fail if published artifacts drift from config/events.json or a blackout is violated.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
    command: ["python3", "-m", "sacebot", "check"],
    cwd: BOT,
    pythonpath: true,
  },
  {
    name: "worker_bot_test",
    description: "Run the Cloudflare bot worker's 8 behaviour tests (no network, no credentials).",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
    command: ["npm", "test"],
    cwd: resolve(BOT, "worker-bot"),
  },
  {
    name: "deploy_dry_run",
    description: "Validate both Cloudflare Worker configs and .env keys without deploying.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
    command: ["python3", "scripts/deploy-cloudflare.py", "--dry-run"],
    cwd: BOT,
  },
];

function secrets() {
  const values = [];
  try {
    for (const line of readFileSync(resolve(BOT, ".env"), "utf8").splitlines()) {
      const text = line.trim();
      if (!text || text.startsWith("#") || !text.includes("=")) continue;
      const value = text.split("=").slice(1).join("=").trim().replace(/^['"]|['"]$/g, "");
      if (value.length >= 8) values.push(value);
    }
  } catch { /* no .env: nothing to redact against */ }
  return values;
}

function redact(text) {
  let out = String(text);
  for (const value of secrets()) out = out.split(value).join("[redacted]");
  return out
    .replace(/cfut_[A-Za-z0-9_-]+/g, "[redacted]")
    .replace(/secret=[^\s&"']+/gi, "secret=[redacted]")
    .replace(/(token|password|api[_-]?key)\s*[:=]\s*\S+/gi, "$1=[redacted]");
}

function respond(id, result) {
  process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id, result }) + "\n");
}

function fail(id, code, message) {
  process.stdout.write(JSON.stringify({
    jsonrpc: "2.0", id, error: { code, message: redact(message) },
  }) + "\n");
}

function runTool(name) {
  const tool = TOOLS.find((t) => t.name === name);
  if (!tool) return `unknown tool: ${name}`;
  const env = { ...process.env };
  if (tool.pythonpath) env.PYTHONPATH = "src";
  try {
    const output = execFileSync(tool.command[0], tool.command.slice(1), {
      cwd: tool.cwd, env, encoding: "utf8", timeout: 60000,
      maxBuffer: 1024 * 1024, stdio: ["ignore", "pipe", "pipe"],
    });
    return `exit=0\n${output}`;
  } catch (error) {
    const body = `${error.stdout || ""}${error.stderr || ""}`;
    return `exit=${error.status ?? "error"}\n${body}`.trimEnd();
  }
}

let buffer = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => {
  buffer += chunk;
  const lines = buffer.split("\n");
  buffer = lines.pop();
  for (const line of lines) {
    if (!line.trim()) continue;
    let message;
    try { message = JSON.parse(line); } catch { continue; }
    if (!("id" in message)) continue; // notifications have no reply

    const method = message.method;
    if (method === "initialize") {
      respond(message.id, {
        protocolVersion: "2025-06-18",
        capabilities: { tools: { listChanged: false } },
        serverInfo: { name: "sacebot", version: "1.0.0" },
      });
    } else if (method === "ping") {
      respond(message.id, {});
    } else if (method === "tools/list") {
      respond(message.id, {
        tools: TOOLS.map(({ name, description, inputSchema }) => ({ name, description, inputSchema })),
      });
    } else if (method === "tools/call") {
      const name = message.params?.name;
      if (!TOOLS.some((t) => t.name === name)) {
        fail(message.id, -32602, `unknown tool: ${name}`);
        continue;
      }
      respond(message.id, {
        content: [{ type: "text", text: redact(runTool(name)).slice(0, 20000) }],
        isError: false,
      });
    } else {
      fail(message.id, -32601, `method not found: ${method}`);
    }
  }
});
process.stdin.on("end", () => process.exit(0));
