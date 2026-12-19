# sace-sources worker

An edge view of `sace-hub` and `sace-calendar`. One deployable, no runtime
dependencies — Cloudflare supplies `fetch`, `caches` and the cron runtime, and this
file supplies the joins.

## Why it exists

- GitHub Pages is unreachable from some networks the club's members use; a Worker
  domain usually is not.
- Both sources are static JSON with no CORS story. This adds it once.
- The cron warm-up means a visitor gets a cache hit instead of waiting on Pages,
  and a Pages outage is invisible until the cache expires.

## Routes

| Route | Returns |
|---|---|
| `/` | Service card: name and route list |
| `/health` | `{ ok: true, time }` — safe to point an uptime check at |
| `/programs` | Learning paths derived from the manifest (`02-workshops/path-<slug>.md`) with each title read from the document's H1 on GitHub, plus `communities` and `four_year_roadmap` |
| `/manifest` | The hub manifest, unchanged |
| `/calendar?days=7` | Proposed slots inside the window, plus `schedule[]` |
| `/calendar.json` | The calendar document, unchanged |

`/programs` and `/calendar` normalise; the `*.json` routes are passthroughs for
clients that want the raw document.

## What it refuses to do

- **No invented dates.** A proposed slot keeps `date: null` and
  `status: "proposed-unconfirmed"`. There is no route that promotes a proposal to
  a booking; that stays a human decision in `calendar.json`.
- **No hardcoded data.** Paths come from the manifest; their human titles come from the path markdown files on GitHub, fetched and cached at the edge. A slug-derived label is used only when a document cannot be read.
- **No writes.** The Worker only `GET`s the hub and calendar documents and their path markdown files.
- **No silent failure.** Upstream problems return `502` with `{ ok: false, error }`;
  unknown routes `404`; non-GET `405`. A page of HTML from a misconfigured Pages
  URL is reported as "did not return JSON", not parsed as an empty document.

## Deploy

```bash
cd worker
npx wrangler login      # once, on your machine
npx wrangler deploy     # prints the *.workers.dev URL
```

Then set the repository variable so the scheduled sync can ping it:

```bash
gh variable set WORKER_URL --body "https://sace-sources.<subdomain>.workers.dev"
```

CI deploys on changes under `worker/**` when `CLOUDFLARE_API_TOKEN` and
`CLOUDFLARE_ACCOUNT_ID` are set as repository secrets, and prints a notice and
skips otherwise.

## Configuration

`wrangler.toml` `[vars]` — all non-secret:

| Var | Default | Meaning |
|---|---|---|
| `HUB_SOURCE` | raw `main` manifest URL | Hub manifest to read (its Pages copy currently 404s) |
| `CALENDAR_SOURCE` | raw `main` calendar URL | Calendar to read |
| `CACHE_TTL_SECONDS` | `900` | Edge cache lifetime |
| `HEALTHCHECK_URL` | unset | Optional ping after each cron warm |

Cron is `*/30 * * * *` (UTC). It refreshes both cache entries and logs the counts
it warmed, so `wrangler tail` shows whether the sources are still readable.

## Local check

```bash
node --check src/index.js
```

For behaviour rather than syntax, stub the platform and call the real handler:

```bash
node --input-type=module -e '
import { readFileSync } from "node:fs";
const hub = readFileSync("../../sace-hub/manifest.json", "utf8");
const cal = readFileSync("../../sace-calendar/calendar.json", "utf8");
globalThis.caches = { default: { match: async () => undefined, put: async () => {} } };
globalThis.fetch = async (u) => new Response(String(u).includes("calendar") ? cal : hub);
const w = (await import("./src/index.js")).default;
const res = await w.fetch(new Request("https://x/programs"), {});
console.log(res.status, (await res.json()).count);
'
```

That is how this worker was verified: 14 learning paths, 10 proposed slots with
`date: null`, `204` on `OPTIONS`, `502` on an upstream failure.
