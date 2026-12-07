# Use the dashboard

Install is in the [README](../README.md#install). Commands below assume the repository directory
and the `.venv` created by `uv sync`. Open the page again later with
`.venv/bin/usagedash open`. A browser reload keeps the previous copy of the page, and `localhost`
can miss the server. The page talks only to `127.0.0.1`.

## Read the page

The header says "Waiting for the first collection" until the first cycle finishes, "Collecting…"
while a cycle runs, and "Collected …" after one finishes. The page asks for quota state every 30
seconds and for token totals every five minutes. **Refresh now** asks the running agent to collect
again. If the agent has stopped, that request fails and the banner at the top says so.

**Quota** is one card per account. A window under the warn threshold (75% by default) shows its
percent and meter. From that threshold the card adds a label:

| Percent used                                                 | Label         |
| ------------------------------------------------------------ | ------------- |
| At or above `warn_percent` (75) and below `critical_percent` | Near limit    |
| At or above `critical_percent` (90) and below 100            | Critical      |
| 100                                                          | Limit reached |

Those two thresholds are config settings. See [Configuration](configuration.md).

The chip on a provider is the advice for that product:

| Chip    | Meaning                                                                                                                                                                                                 |
| ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Stay    | Every blocking window on the account in use is under the critical threshold.                                                                                                                            |
| Switch  | Another account that is being read is under the critical threshold.                                                                                                                                     |
| Wait    | The account in use is at or above the critical threshold, and no other account is known to be under it. The advice line names a reset only when that account is out of quota and a reset time is known. |
| Verify  | Another account might be under the critical threshold, and it is not being read right now.                                                                                                              |
| No data | No working account is signed in, the working login is not read (always the case for Gemini), no blocking limit has been read, or the account in use has no current reading.                             |

**Rename** on a card changes the label the page shows. It does not change the login.

An empty card, **Account not seen yet**, means the page is waiting for another account of that
product. The default is two accounts per product. See [Add an account](#add-an-account).

**Token usage** is this Mac's session files for the last 24 hours, 7 days, or 30 days. The chart,
the account table, and **By model** are the same stored hours. The count menu chooses all tokens,
all tokens except cache reads, or output only. Usage the dashboard cannot match to a signed-in
account, including use from before it knew who was logged in and use while nobody was logged in,
is listed as **Unattributed (before tracking)**.

**Retail API cost** prices those tokens at each vendor's published pay-as-you-go rate for a short
prompt, rounded to the nearest dollar. The all-accounts row is the sum of those rounded figures. A
model with no published rate for a component that was used stays in the table, under **Unpriced**,
and is left out of the dollar total. The rate assumptions are in
[Known limitations](known-limitations.md#the-retail-api-cost-uses-the-short-prompt-standard-rate).

The rates start from a table in the code. **Check rates** reads the Claude, OpenAI, Gemini, and
xAI pricing pages through [Firecrawl](https://www.firecrawl.dev) and stores the rates they state.
A new model gets a price, and a changed price replaces the listed one. Store the Firecrawl API
key once with `.venv/bin/usagedash rates set-key`. The keychain tool asks for it. Without a key,
the error banner at the top of the page says so and the stored rates stay as they were. Under
**Cost by model**, the **Rate** column says Listed or Fetched. `.venv/bin/usagedash rates reset`
drops every fetched rate and prices from the listed table again. Gemini checks resolve promotional
dates and select standard short-prompt text prices. Run a check again after a promotion ends.

**Data sources** lists each login the collector asked. A chip there is OK, Info, Waiting, or
Error. A source that is logged out, and has nothing to report yet, is not a failure.

`usagedash status` prints the same stored quota. The lines below are the shape of that output.
Names, percents, plans, and times are illustrative.

```text
Claude: Work has 80% headroom.
  Work [active] Pro
    <window label>               20.0% used  resets <ISO-8601 time>  (live, as of <ISO-8601 time>)
```

The bracket is `active` for the account in use, `logged in` for another account with a live
reading, or `logged out`. Freshness is `live`, `stale`, or `projected`. A source that is not OK
is printed after the accounts as `[info]`, `[warning]`, or `[error]`.

## Add an account

A working login is the account currently signed in to `claude`, `codex`, or `grok` in your normal
home directory. An extra account is a standing login: its own home under the dashboard's data
directory, read on the same schedule, without switching the account your terminal uses.

Run one login at a time, in a terminal you can see. The vendor CLI waits there until its own
sign-in finishes. The dashboard does not ask for a password of its own.

```bash
.venv/bin/usagedash login claude --name work
.venv/bin/usagedash login codex --name personal
.venv/bin/usagedash login grok --name work
.venv/bin/usagedash login gemini --name personal
```

`--name` identifies the standing home. Use 1–32 characters from `a-z`, `0-9`, and `-`, starting
with a letter or a digit. Omit it and the name is `standing`, so the home is
`homes/claude-standing` (or `codex-`, `grok-`, or `gemini-`). Reusing a name signs that home in
again. A new name creates a separate home. For Gemini, agy opens with the login the home already
has. Run `/logout` in agy first to sign that home in as another account. Quitting agy before
signing in registers nothing. The vendor sign-in decides which account that home tracks, so two
homes signed in to the same account still produce one card. Each home is
`~/Library/Application Support/ai-usage-dashboard/homes/<tool>-<name>`.

When the sign-in succeeds, the login is written to `config.toml` and an agent that serves this
same data directory is restarted. The account appears after the next collection. A failed sign-in
adds no login. If the command tells you to run `usagedash agent install`, do that, then `open`
again. The working login is left as it is.

Claude Code keeps each sign-in in the keychain under your macOS account name. The dashboard asks
for that item by that name. A Claude standing login that shows "Claude Code reported no plan
limits for this login" was probably signed in under another name by an earlier version. Sign that
home in again with the same `--name`.

Gemini quota is read through `agy`, and only from a standing login. Polling the working
`~/.gemini` on every cycle would start `agy` there every five minutes. `usagedash login gemini`
opens `agy` in the standing home. Sign in with the Google account to track, then quit `agy`
without sending a message. agy keeps its login in the keychain under one fixed name, so each
Gemini home gets a keychain of its own,
`homes/gemini-<name>/Library/Keychains/usagedash.keychain-db`. The login keychain and the working
`~/.gemini` login are left as they are.

The dashboard reads a working credential and does not copy it or refresh it. Refreshing a working
credential from outside the vendor CLI can sign that CLI out. A standing login lets the vendor CLI
refresh its own isolated session.

To show more than one empty card per product, set `expected_accounts_per_provider` in the config
file. The setting only draws placeholders, from 1 to 20. Accounts you have already connected stay
on the page either way.

## Everyday commands

| Command                                           | What it does                                                                  |
| ------------------------------------------------- | ----------------------------------------------------------------------------- |
| `.venv/bin/usagedash version`                     | Print the version of this checkout.                                           |
| `.venv/bin/usagedash open`                        | Open the private page in your browser.                                        |
| `.venv/bin/usagedash status`                      | Print the latest stored quota readings.                                       |
| `.venv/bin/usagedash collect`                     | Run one collection now and print the outcome.                                 |
| `.venv/bin/usagedash agent status`                | Say whether launchd has the agent loaded.                                     |
| `.venv/bin/usagedash agent install`               | Install or replace the agent and start it.                                    |
| `.venv/bin/usagedash agent uninstall`             | Stop the agent and remove its property list. Data and logs stay.              |
| `.venv/bin/usagedash serve`                       | Run the server in the foreground. The agent is the usual way to run it.       |
| `.venv/bin/usagedash login <tool> --name <label>` | Sign in an extra account. `<tool>` is `claude`, `codex`, `grok`, or `gemini`. |
| `.venv/bin/usagedash rates set-key`               | Store a Firecrawl API key in the login keychain. The keychain tool asks.      |
| `.venv/bin/usagedash rates update`                | Fetch the vendors' rates now and print what changed.                          |
| `.venv/bin/usagedash rates reset`                 | Remove every fetched rate and price from the listed table again.              |

`rates update` exits 1 when a pricing page could not be fetched or read. The other pages are still
stored.

`collect` exits 0 when every source is fine, including a source that is logged out and has nothing
to report. It exits 1 when a source would show as Waiting or Error. Ctrl-C exits 130.

`agent uninstall` removes the launchd service. It keeps the data directory and the logs. Run it
only when you mean to stop collection. Installing again continues the same database.

## What the numbers mean

Quota is the account's subscription window and includes use on every device. Token totals are the
session files on this Mac.

Claude, Codex, and Grok tokens are scanned from the working login's home (`~/.claude`,
`~/.codex`, `~/.grok`), which is read in direct mode. A standing home for those three tools is
read for quota and is not scanned for tokens. Grok reads two trees in that home:
`sessions/<project>/<session>/usage.json` from the CLI, and
`agent-host/sessions/<session>/usage.json` from the agent host, which is where sessions have
been written since 2026-12-01. Each file is counted on its own. Claude and Grok files do not
name the account, so the tokens that are scanned follow the login timeline recorded for that
working home. A Codex home
copied whole into another configured home that is also scanned is counted in both.

Gemini token use is read from Antigravity transcripts in each configured Gemini home and, from the
first Gemini source, in the working `~/.gemini` unless that directory is already a standing
source. Responses match the email that session's CLI log signed in as, or the standing home's
login timeline when no session log is present. The Gemini chip reads **No data**. Its advice says
which account is in use is unknown, because the working `~/.gemini` quota is never polled.

A reset time the vendor reports as already earlier than the reading clears none of the measured
usage, so that window keeps its usage and has no known reset time. A reset still ahead of the
reading is what the pace and the **Wait** advice use, and the window is treated as empty once that
reset has passed. An account that is not being read can be marked **Verify**. It is not offered as
a switch, because it may have been used since the last reading.

Grok's plan window comes from `grok usage`. That command runs in a private directory and does
not open the interactive Grok session or its MCP servers. A stated 0% is 0%. The usage answer
does not include the prepaid balance the older billing answer reported, so that line is not shown.
A working login
is read while the credential the CLI would refresh still has more than five minutes left. When the
auth file holds a Cursor hub session, that session's token is the one checked, and the xAI access
token may already have expired. The account is whoever `grok whoami` names. That can be a different
person from the xAI login left in the same file, and the hub session's own user id is not an
account. If that session cannot be read, or its token would have to be refreshed, the xAI login
is not shown in its place. Without that session, an expired xAI token stays unread until you use
Grok again. A
standing home signed in before the unified CLI has no hub session, so the CLI reports it as not
signed in until `usagedash login grok` is run again. A login a source recorded and never measured
is not shown once no source still has it. A Cursor hub session stored as its own account before
that session was skipped is that kind of login, so it is not another card.

Codex code-review and per-feature pools are shown and do not, by themselves, mark the account out
of quota. A limit Codex reports as reached does.

A Gemini card shows each pool Antigravity reports, each with a weekly and a five-hour window. Only
the Gemini pool marks the account out of quota. The Claude and GPT pool that Antigravity also
offers is shown and is a separate allowance.

The first collection reads session files modified within the last 35 days (`backfill_days`). That
cutoff stays put, so a file modified later is still read. Token rows are kept for 400 days. Quota
history is kept for 90 days.

## Update or remove

How to see the version you are running, and how to move this checkout forward, is in
[Upgrading](upgrading.md). From the repository directory:

```bash
git fetch origin main
git merge --ff-only origin/main
uv sync
.venv/bin/usagedash version
.venv/bin/usagedash agent install
.venv/bin/usagedash doctor
.venv/bin/usagedash open
```

`agent install` replaces the running agent. Until it does, the agent keeps running the code it
started with. `open` rewrites the page so the browser gets the new copy. A browser reload alone
keeps the previous page.

The database schema is version 3. Version 0.2.0 does not change it. A newer checkout can move the
database forward the first time it runs. A checkout from before that change refuses the database
when it starts. Try an unmerged branch against a scratch `USAGEDASH_DATA_DIR`, and leave the real
data directory on the code the installed agent runs.

To stop collection:

```bash
.venv/bin/usagedash agent uninstall
```

That removes the launchd service and keeps the data directory and the logs.

## Security

The server accepts connections on `127.0.0.1` only. The page proves each request with an access
token that stays in the private page file, and it checks the dashboard's signature on each answer.
The token is not put in the browser's storage, a cookie, a URL, or a command argument, and the
page does not send it on the wire. Working Claude and Codex quota reads send the vendor
CLI's live access token from this process. Grok, standing logins, and Gemini quota reads are the vendor
CLI's own request. The dashboard does not copy a working credential into its own store.

**Check rates** and `usagedash rates update` send Firecrawl the address of each of four public
pricing pages, with the Firecrawl key. Nothing about an account, a token count, or a cost is sent.
The key is an item in the login keychain. It is not in the config file or the database.

A config file or data directory that another macOS account could replace is refused. A standing
home that another account could change is refused, because the vendor CLI reads its configuration
from there.

The design of the page token, and what was tried and withdrawn, is in
[Known limitations](known-limitations.md#the-access-token-is-created-once-and-stays-valid).
The files that hold the token and the database are in
[Configuration](configuration.md#files-on-this-mac).
