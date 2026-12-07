# Architecture

This is the system on `main`. Package version 0.2.0. Schema version 3. A hosted view is described
in [Roadmap](roadmap.md) and is not part of this design.

The decision record for people changing the code is [CLAUDE.md](../CLAUDE.md). This page is the
map. It does not repeat every constraint in that file.

## What runs

A launchd agent runs `python -P -m usagedash serve` with its working directory set to the data
directory. The process is a FastAPI app on `127.0.0.1`, plus a collection loop. The browser opens
a private HTML file that `usagedash open` writes. That file inlines the stylesheet and the page
modules, holds the access token, and sends signed requests to the loopback server.

```mermaid
flowchart TB
  subgraph sources [Read on each cycle]
    direct[Direct mode: working Claude, Codex, and Grok homes]
    standing[CLI mode: standing homes, including every Gemini login]
  end
  collector[collector.py: one source at a time]
  store[(usage.db)]
  project[projection.py and tokens.py]
  api[api.py on 127.0.0.1]
  page[open-dashboard.html]
  direct --> collector
  standing --> collector
  collector --> store
  store --> project
  project --> api
  page -->|"signed and sealed /api calls"| api
```

Collection is one cycle at a time, including a manual `usagedash collect`, because a scanner's
file position and the usage it stores are separate transactions. The spacing between cycles is
measured from when the last attempt returned. The default spacing is 300 seconds.

For each source the cycle reads quota, records who is logged in, then scans tokens when that
source has a scanner. A failure on one source is stored for that source and the cycle continues.
A 429 backs that source off in the running process. A new process, including a manual
`usagedash collect`, asks it again.

## Where a login is read

Wiring is `src/usagedash/wiring.py`.

**Working Claude, Codex, and Grok** use direct mode. The live credential is read and left in
place. Grok's quota read goes through its CLI reader while the working token has more than five
minutes left. Tokens are scanned from that home. Grok's are the CLI tree `sessions` and the
agent-host tree `agent-host/sessions`.

**Standing Claude, Codex, and Grok** use CLI mode. The vendor CLI answers in its own home and
refreshes its own session. Those homes are not scanned. Moving a home to CLI mode stops scanning
it, and the collector clears an earlier token error for that source.

**Gemini** is CLI mode only, through `agy -p /usage`. There is no direct reader and no default
home. Tokens are scanned from each standing home. The first Gemini source also scans `~/.gemini`
unless that directory is already a standing source.

Working Claude and Codex send the live access token to the vendor usage endpoint themselves
(`src/usagedash/providers/claude.py`, `src/usagedash/providers/codex.py`). They do not start the
vendor CLI for that read. Grok's direct read, every standing login, and Gemini go through the
vendor CLI. Those CLI reads, verified when they were adopted, are Claude `get_usage`, Codex
`account/rateLimits/read`, Grok `grok usage --json`, and Antigravity `agy -p /usage`. A vendor change
shows up as a schema error under Data sources. The matching model lives in `src/usagedash/providers/`.

Identity is taken from the quota read, or asked of the source after a read that gave none. It is
not asked before the read. Claude and Grok session files do not name the account, so scanned
tokens follow the login timeline for that home. Gemini transcripts match the email in that home's
Antigravity CLI log, and fall back to the standing home's timeline when no session log is present.

## What the page is allowed to believe

`src/usagedash/projection.py` turns stored readings into window state and advice. A window rolls
forward to empty only when its reset time is later than the reading that reported it. Advice says
Switch only for an account that is being read now. An account that is not being read can be
Verify. An active account with no current reading is No data.

`src/usagedash/tokens.py` buckets the hourly rows in the viewer's time zone. The chart, the
account table, and the per-model table come from one query.

`src/usagedash/pricing.py` attaches the published short-prompt rate, or a fetched rate when one is
stored. Costs are integer microdollars, rounded half up once per model row. The page shows each
figure to the nearest dollar. Fetched rates are written only when you run Check rates or
`usagedash rates update` (`src/usagedash/rate_updates.py`, `src/usagedash/rate_pages.py`).

## Trust boundary

- The listener is `127.0.0.1`. Working Claude and Codex quota reads are this process's requests
  to those vendors, using the CLI's live token. Grok, standing logins, and Gemini are the vendor
  CLI's own request. A Grok quota read points that CLI's `GROK_HOME` at a private directory under
  the data directory and `GROK_AUTH_PATH` at the account's `auth.json`, and turns off MCP and the
  session registry, so the poll does not open the interactive home's sessions or its MCP logins.
  Check rates sends Firecrawl four public pricing-page URLs and the Firecrawl
  key. Token counts and costs stay on this Mac.
- The access token is created once, by linking a finished file into place, and stays valid so a
  launchd restart does not sign the open browser out. The page signs each request with it and
  checks the signature on the answer. Bodies are sealed. The design and the remaining accepted
  cases are in [Known limitations](known-limitations.md#the-access-token-is-created-once-and-stays-valid).
- Vendor credentials stay in the vendor CLIs and, for Claude and Gemini, in keychains. A Gemini
  standing home has its own keychain under that home. The dashboard does not copy a working
  credential into `usage.db`.
- The data directory, standing homes, logs, database, config, and token are owner-only, including
  the macOS access-control list. A directory another account could replace is refused.
- Every vendor executable is checked at launch for ownership, ancestry, mode, and ACLs before it
  is started (`src/usagedash/executables.py`).

## Store

`src/usagedash/db.py` opens SQLite at `usage.db` in the data directory. `SCHEMA_VERSION` is 3.
Token rows are kept for 400 days (`USAGE_RETENTION`). Quota snapshots are kept for 90 days
(`SNAPSHOT_RETENTION`), including the step still in effect at the cutoff. Account ids leave the
API as decimal text.

API reads use a separate connection and do not wait for a collection cycle's write lock.

## Repository map

The module table in [CLAUDE.md](../CLAUDE.md) is the full list. The entry points a change usually
touches are:

| Path                         | Role                                                                       |
| ---------------------------- | -------------------------------------------------------------------------- |
| `src/usagedash/cli.py`       | Commands: `serve`, `collect`, `status`, `open`, `agent`, `login`, `rates`. |
| `src/usagedash/agent.py`     | The launchd property list and its install and uninstall.                   |
| `src/usagedash/collector.py` | One collection cycle.                                                      |
| `src/usagedash/api.py`       | HTTP routes, the page guard, and the background loop.                      |
| `src/usagedash/static/`      | The page. Render only. Decisions are made on the server.                   |
| `tests/`                     | Python tests. `tests/js/` is the page, run with `node --test`.             |
