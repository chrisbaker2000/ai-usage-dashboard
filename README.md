# AI usage dashboard

[![tests](https://github.com/chrisbaker2000/ai-usage-dashboard/actions/workflows/ci.yml/badge.svg)](https://github.com/chrisbaker2000/ai-usage-dashboard/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-82d7b6.svg)](LICENSE)
![macOS](https://img.shields.io/badge/platform-macOS-8997a7.svg)
![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-6b9ff5.svg)

A local Mac dashboard for the Claude, Codex, Grok, and Gemini subscription accounts you sign in on
this computer. It shows quota windows and reset times, token use from this Mac's session files, and
what those tokens would have cost at the vendors' published short-prompt API rates. Gemini quota is
read from a standing login, not from the account signed in to `agy` in your normal home.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/dashboard-dark.png" />
  <source media="(prefers-color-scheme: light)" srcset="docs/images/dashboard-light.png" />
  <img src="docs/images/dashboard-dark.png" alt="AI usage dashboard showing six demo accounts across Claude, Codex, and Grok, with quota meters, reset times, and usage sparklines." width="1440" />
</picture>

_Real dashboard, synthetic demo accounts. Follows your Mac's light or dark appearance._

- **See your headroom.** Quota windows, reset times, and advice on which account to use.
- **Understand your usage.** Token history by account and model, with comparable retail API cost.
- **Keep it local.** Your accounts and data stay on your Mac. No API key or frontend build required.

[Install](#install) · [Upgrade](#upgrade) · [Troubleshoot](#troubleshooting) · [Add an account](#add-an-account) · [Docs](docs/README.md) · [Changelog](CHANGELOG.md) · [Security](SECURITY.md) · [Contribute](CONTRIBUTING.md)

The page is served on this Mac only, at <http://127.0.0.1:8787>, by a launchd agent that keeps
collecting while you are logged in. It is not a shared or hosted service. Each person runs their own
copy and connects their own accounts. Nothing in this repository is an account, a token, or a
reading. The dashboard does not send readings or credentials to the person who published it.

## Install

You need:

- macOS. The agent is a launchd service, and Claude's working login is read from the macOS keychain.
- [uv](https://docs.astral.sh/uv/), and Python 3.13 or newer. `uv sync` creates `.venv` from the
  lockfile. If it cannot find Python 3.13, install that version and run it again.
- The vendor CLIs for any standing logins you add, and the Grok CLI for working-login quota reads.
  Check that each command you need (`claude`, `codex`, `grok`, or `agy` for Gemini) runs in this
  terminal. The page shows a product even when its CLI is absent. Gemini needs `agy`, and it is
  added with `usagedash login gemini` rather than by signing in to the working home.

Keep the clone out of Desktop, Documents, Downloads, and iCloud Drive: macOS can refuse to let a
background agent read files there. A folder such as `~/Developer` is safe.

### Let a coding agent install it

Most people will want to hand this to a coding agent: Claude Code, Codex, Grok, or any agent that can
run commands in a terminal. Start it in a terminal **on the Mac that should run the dashboard**, not
in a cloud or sandboxed session, because the install registers a launchd agent for your macOS account
on that Mac. Paste this prompt as it is:

```text
Install the AI usage dashboard on this Mac and open it. Repository: https://github.com/chrisbaker2000/ai-usage-dashboard

Do each step, check its result, and stop at the first failure you cannot fix by following these instructions.

1. Check this is macOS: `uname -s` must print Darwin.
2. Check `uv --version` works. If uv is missing, run `brew install uv` when Homebrew is present. If Homebrew is not present, stop and tell me; do not run a downloaded installer script without asking me first.
3. Clone the repository to ~/Developer/ai-usage-dashboard (create ~/Developer if needed). Never clone into Desktop, Documents, Downloads, or iCloud Drive: macOS can block a background agent from reading those. If the folder already exists, verify it before anything else: `[ "$(git -C ~/Developer/ai-usage-dashboard remote get-url origin)" = https://github.com/chrisbaker2000/ai-usage-dashboard.git ]` must exit 0 and print nothing (never print the remote's address, which can carry a credential), `git -C ~/Developer/ai-usage-dashboard status --porcelain` must print nothing, and after `git -C ~/Developer/ai-usage-dashboard fetch origin main`, `git -C ~/Developer/ai-usage-dashboard merge-base --is-ancestor HEAD origin/main` must exit 0, which means the checkout holds no commit that is not on the repository's main branch. If any of the three fails, stop and tell me without showing the remote's address, and do not pull, sync, or run anything from that folder. Otherwise run `git -C ~/Developer/ai-usage-dashboard merge --ff-only origin/main` instead of cloning.
4. In that folder run `uv sync`. If it says it cannot find Python 3.13, run `uv python install 3.13`, then `uv sync` again.
5. In that folder run `.venv/bin/usagedash agent install`. Warnings about directories left off the agent's PATH are normal. The command waits about 20 seconds for the dashboard and exits 0 only when the dashboard answers.
6. Run `.venv/bin/usagedash doctor` and read all of it, even if step 5 exited 0: an older process can answer the health check while the new agent has failed. Fix the first line marked FAIL using the Troubleshooting section of README.md in the repository, then run `.venv/bin/usagedash agent install` and `.venv/bin/usagedash doctor` again. Repeat until doctor's last line starts with "Result: all" or "Result: working".
7. Run `.venv/bin/usagedash open`.

Rules:
- Never read, print, copy, or send credentials: the contents of ~/.claude, ~/.codex, ~/.grok, ~/.gemini, the macOS keychain, the access-token file, or open-dashboard.html.
- Do not use sudo, edit the launchd property list by hand, run launchctl yourself, or change the repository's code.
- Do not change file permissions yourself outside the repository folder. The usagedash commands make their own files (the config file, the agent's property list, the data folder) owner-only as they read or install them; that is expected. If a fix needs any other permission change, tell me what and why, and wait for me.
- If you need something these steps do not cover, stop and ask me.

When you finish, tell me: the last line of `usagedash doctor`, the address the dashboard is on, and which of the claude, codex, grok, and agy CLIs doctor found.
```

The agent runs these commands as you, so read the prompt before you paste it. The other prompts are
here when you need them.

<details>
<summary>Prompt: the install failed or the dashboard is not working</summary>

```text
The AI usage dashboard in ~/Developer/ai-usage-dashboard is not working. Find out why and fix it without changing its code.

1. In that folder run `.venv/bin/usagedash doctor` and read all of it.
2. Fix the first line marked FAIL using the Troubleshooting section of README.md in that folder. Then run `.venv/bin/usagedash agent install`, then `.venv/bin/usagedash doctor` again. Repeat until doctor's last line starts with "Result: all" or "Result: working".
3. Run `.venv/bin/usagedash open`.

Rules:
- Never read, print, copy, or send credentials: the contents of ~/.claude, ~/.codex, ~/.grok, ~/.gemini, the macOS keychain, the access-token file, or open-dashboard.html.
- Do not use sudo, edit the launchd property list by hand, run launchctl yourself, or change the repository's code.
- Do not change file permissions yourself outside the repository folder. The usagedash commands make their own files (the config file, the agent's property list, the data folder) owner-only as they read or install them; that is expected. If a fix needs any other permission change, tell me what and why, and wait for me.
- If a fix is not in the Troubleshooting section, stop and show me the doctor output instead of guessing.

When you finish, tell me what was wrong, what you changed, and the last line of `usagedash doctor`.
```

</details>

<details>
<summary>Prompt: add another Claude, Codex, Grok, or Gemini account</summary>

Signing in is interactive and needs you, so this prompt has the agent set it up and check it, and has
you run the sign-in yourself. In Claude Code, type `!` before a command to run it in the session.

```text
Help me add another account to the AI usage dashboard in ~/Developer/ai-usage-dashboard. Signing in is interactive and needs me, so never try to sign in for me and never ask for or handle a password, code, or token.

1. Ask me which product (claude, codex, grok, or gemini) and a short name for this login: 1 to 32 characters from a-z, 0-9, and "-", starting with a letter or a digit.
2. For claude, codex, or grok, check the vendor CLI runs with `<product> --version`. For gemini, check `agy --version`. If it does not, tell me to install it and stop.
3. Tell me to run `.venv/bin/usagedash login <product> --name <name>` myself, in this folder, in a terminal I can see. Wait for me to say it finished.
4. Then run `.venv/bin/usagedash doctor` and `.venv/bin/usagedash collect`, and tell me whether the new account reads ok.

Rules:
- Never read, print, copy, or send credentials: the contents of ~/.claude, ~/.codex, ~/.grok, ~/.gemini, the macOS keychain, the access-token file, or open-dashboard.html.
- Do not use sudo, edit the launchd property list by hand, run launchctl yourself, or change the repository's code.
```

</details>

<details>
<summary>Prompt: update to the latest version</summary>

```text
Update the AI usage dashboard in ~/Developer/ai-usage-dashboard to the latest version.

1. In that folder, verify it before anything else: `[ "$(git remote get-url origin)" = https://github.com/chrisbaker2000/ai-usage-dashboard.git ]` must exit 0 and print nothing (never print the remote's address, which can carry a credential), `git status --porcelain` must print nothing, and after `git fetch origin main`, `git merge-base --is-ancestor HEAD origin/main` must exit 0, which means the checkout holds no commit that is not on the repository's main branch. If any of the three fails, stop and tell me without showing the remote's address, and do not pull, sync, or run anything from that folder. Otherwise run `git merge --ff-only origin/main`. If it fails, stop and tell me.
2. Run `uv sync`.
3. Run `.venv/bin/usagedash version`.
4. Run `.venv/bin/usagedash agent install`, then run `.venv/bin/usagedash doctor` and read all of it whatever install's exit status was: an older process can answer the health check while the new agent has failed. If doctor reports a FAIL, follow the Troubleshooting section of README.md, then run both commands again until doctor reports no FAIL.
5. Run `.venv/bin/usagedash open`.

Never read, print, copy, or send credentials, and do not use sudo or change the repository's code. When you finish, tell me the version from step 3, the heading for that version in CHANGELOG.md, and the last line of `usagedash doctor`.
```

</details>

<details>
<summary>Prompt: remove the dashboard</summary>

```text
Remove the AI usage dashboard from this Mac, keeping my data.

1. In ~/Developer/ai-usage-dashboard run `.venv/bin/usagedash agent uninstall`. It stops the launchd agent and removes its property list. Data and logs stay.
2. Run `.venv/bin/usagedash agent status` and confirm it says "not loaded".
3. Do not delete the repository folder, ~/Library/Application Support/ai-usage-dashboard, or ~/Library/Logs/ai-usage-dashboard. Tell me they are still there, and that deleting them is my choice.

Do not use sudo or run launchctl yourself.
```

</details>

### Install it yourself

```bash
git clone https://github.com/chrisbaker2000/ai-usage-dashboard.git
cd ai-usage-dashboard
uv sync
.venv/bin/usagedash agent install
.venv/bin/usagedash open
```

Run `agent install` from a normal terminal, not a restricted environment. The agent records this
shell's home directory, the CLIs it found, and a checked PATH. It starts now and again at each
macOS login. Install warnings about directories left off PATH are expected when those directories are
missing or another account could change them. They are not errors.

`agent install` then waits about 20 seconds for the dashboard to answer. It exits 0 once it does, and
that is the sign the install worked. If it exits 1, the agent is installed but nothing is serving
yet. The output shows what launchd says and the last lines of the agent's logs, and
`.venv/bin/usagedash doctor` explains the rest: see [Troubleshooting](#troubleshooting).

`open` writes a private page and opens it in your browser. That file is the dashboard, and it is
how this browser is allowed to read the server. If it reports that nothing answered, run
`.venv/bin/usagedash doctor`. A stopped agent does not write a page.

The accounts already signed in as your working Claude (`~/.claude`), Codex (`~/.codex`), and Grok
(`~/.grok`) logins are tracked with no extra step. Gemini is not: polling `agy` in `~/.gemini`
would start that CLI in your working home on every cycle. Add a Gemini account with
`usagedash login gemini`. Once a standing Gemini login exists, token totals from `~/.gemini` are
read too. The header says "Waiting for the first collection"
until the first cycle finishes. Collection then repeats about every five minutes. **Refresh now**
asks the running agent to collect again.

## Read the page

**Quota** is one card per account. A window is **OK**, **Near limit** (75%), **Critical** (90%), or
**Limit reached** (100%). Those thresholds are the defaults and can be changed in the config file.
The chip on a provider is the advice for that product:

| Chip    | Meaning                                                                                                                                                                                                 |
| ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Stay    | Every blocking window on the account in use is under the critical threshold.                                                                                                                            |
| Switch  | Another account that is being read is under the critical threshold.                                                                                                                                     |
| Wait    | The account in use is at or above the critical threshold, and no other account is known to be under it. The advice line names a reset only when that account is out of quota and a reset time is known. |
| Verify  | Another account might be under the critical threshold, and it is not being read right now.                                                                                                              |
| No data | No working account is signed in, no blocking limit has been read, or the account in use has no current reading.                                                                                         |

**Rename** on a card changes the label the page shows. It does not change the login.

An empty card, **Account not seen yet**, means the page is waiting for another account of that
product. The default is two accounts per product. See [Add an account](#add-an-account).

**Token usage** is this Mac's session files for the last 24 hours, 7 days, or 30 days. The chart, the
account table, and **By model** are the same stored hours. The count menu chooses all tokens, all
tokens except cache reads, or output only. Usage the dashboard cannot match to a signed-in account,
including use from before it knew who was logged in and use while nobody was logged in, is listed as
**Unattributed (before tracking)**.

**Retail API cost** prices those tokens at each vendor's published pay-as-you-go rate for a short
prompt, rounded to the nearest dollar. The all-accounts row is the sum of those rounded figures. A
model with no published rate for a component that was used stays in the table, under **Unpriced**,
and is left out of the dollar total. The figure is not the subscription charge. The rate assumptions
are in [docs/known-limitations.md](docs/known-limitations.md).

The rates come from a table in the code. **Check rates** reads the Claude, OpenAI, Gemini, and xAI pricing pages
through [Firecrawl](https://www.firecrawl.dev) and stores the rates they state, so a new model gets a
price and a changed price replaces the listed one. It needs a Firecrawl API key, stored once with
`.venv/bin/usagedash rates set-key`; without one the button says so and nothing else changes. Under
**Cost by model**, the **Rate** column says whether a model's rate is the listed one or a fetched one.
`.venv/bin/usagedash rates reset` goes back to the listed table.

**Data sources** lists each login the collector asked, and any waiting state or error. A source that
is logged out, and has nothing to report yet, is not a failure.

Open the dashboard again later with `.venv/bin/usagedash open`, from this repository. Use that
command after an update. A browser reload keeps the previous copy of the page, and the address
`localhost` can miss the server. The page talks only to `127.0.0.1`.

## Add an account

A working login is the account currently signed in to `claude`, `codex`, or `grok` in your normal
home directory. Gemini has no working-login poll. An extra account is a **standing login**: its own
home under the dashboard's data directory, read on the same schedule, without switching the account
your terminal uses. A Gemini account is always a standing login.

Run one login at a time, in a terminal you can see. The vendor CLI waits there until its own sign-in
finishes. The dashboard does not ask for a password of its own.

```bash
.venv/bin/usagedash login claude --name work
.venv/bin/usagedash login codex --name personal
.venv/bin/usagedash login grok --name work
.venv/bin/usagedash login gemini --name personal
```

`--name` identifies the standing home. Use 1–32 characters from `a-z`, `0-9`, and `-`, starting with
a letter or a digit. Omit it and the name is `standing`, so the home is `homes/claude-standing` (or
`codex-`, `grok-`, or `gemini-`). Reusing a name signs that home in again. A new name creates a
separate home. For Gemini, `agy` opens with the login the home already has. Run `/logout` in `agy`
first to sign that home in as another account. Quitting `agy` before signing in registers nothing.
The vendor sign-in decides which account that home tracks, so two homes signed in to the same
account still produce one card. Each home is
`~/Library/Application Support/ai-usage-dashboard/homes/<tool>-<name>`.

When the sign-in succeeds, the login is written to `config.toml` and an agent that serves this same
data directory is restarted. The account appears after the next collection. A failed sign-in adds no
login. If the command tells you to run `usagedash agent install`, do that, then `open` again. The
working login is left as it is.

Claude Code keeps each sign-in in the keychain under your macOS account name. The dashboard asks for
that item by that name, and runs every Claude sign-in and read with it, whatever `USER` your shell
has. A Claude standing login that shows "Claude Code reported no plan limits for this login" was
probably signed in under another name by an earlier version: sign that home in again with the same
`--name`.

Gemini quota is read through `agy`, and only from a standing login. `usagedash login gemini` opens
`agy` in the standing home. Sign in with the Google account to track, then quit `agy` without
sending a message. `agy` keeps its login in the keychain under one fixed name, so each Gemini home
gets a keychain of its own, `homes/gemini-<name>/Library/Keychains/usagedash.keychain-db`. The login
keychain and the working `~/.gemini` login are left as they are.

The dashboard reads a working credential and does not copy it or refresh it. Refreshing a working
credential from outside the vendor CLI can sign that CLI out. A standing login lets the vendor CLI
refresh its own isolated session. Quota reads do not spend model quota.

To show more than one empty card per product, set `expected_accounts_per_provider` in the config
file. The setting only draws placeholders, from 1 to 20. Accounts you have already connected stay on
the page either way.

## Everyday commands

Run these from the repository directory.

| Command                                   | What it does                                                             |
| ----------------------------------------- | ------------------------------------------------------------------------ |
| `.venv/bin/usagedash version`             | Print the version of this checkout.                                      |
| `.venv/bin/usagedash open`                | Open the private page in your browser.                                   |
| `.venv/bin/usagedash doctor`              | Check the whole installation and say what to fix. Starts nothing.        |
| `.venv/bin/usagedash status`              | Print the latest stored quota readings.                                  |
| `.venv/bin/usagedash collect`             | Run one collection now and print the outcome.                            |
| `.venv/bin/usagedash agent status`        | Say whether launchd has the agent loaded and running, with pid and logs. |
| `.venv/bin/usagedash agent install`       | Install or replace the agent and start it.                               |
| `.venv/bin/usagedash agent uninstall`     | Stop the agent and remove its property list. Data and logs stay.         |
| `.venv/bin/usagedash serve`               | Run the server in the foreground. The agent is the normal way to run it. |
| `.venv/bin/usagedash login <tool> --name` | Sign in an extra account. `<tool>` is `claude`, `codex`, `grok`, or `gemini`. |
| `.venv/bin/usagedash rates set-key`       | Store a Firecrawl API key in the login keychain. The keychain tool asks. |
| `.venv/bin/usagedash rates update`        | Fetch the vendors' rates now and print what changed.                     |
| `.venv/bin/usagedash rates reset`         | Remove every fetched rate and price from the listed table again.         |

`rates update` exits 1 when a pricing page could not be fetched or read; the other pages are still
stored.

`collect` exits 0 when every source is fine, including a source that is logged out and has nothing
to report. It exits 1 when a source would show as waiting or as an error. Ctrl-C exits 130.

## What the numbers mean

Quota is the account's subscription window and includes use on every device. Token totals are the
session files on this Mac. Claude and Grok files do not name the account, so those tokens follow the
login timeline recorded here. A Codex home copied whole into another configured home is counted in
both.

A reset time the vendor reports as already earlier than the reading clears none of the measured
usage, so that window keeps its usage and has no known reset time. A reset still ahead of the
reading is what the pace and the **Wait** advice use, and the window is treated as empty once that
reset has passed. An account that is not being read can be marked **Verify**. It is not offered as
a switch, because it may have been used since the last reading.

Grok can report 0% used when the billing response leaves the percentage out and still states a
complete period. The card says that 0% was not a stated value. A Grok working token that has expired,
or has five minutes or less left, stays unread until you use Grok again. A standing Grok login keeps
its own session.

Codex code-review and per-feature pools are shown and do not, by themselves, mark the account out of
quota. A limit Codex reports as reached does.

The first collection reads session files modified within the last 35 days (`backfill_days`). That
cutoff stays put, so a file modified later is still read. Token rows are kept for 400 days. Quota
history is kept for 90 days.

## Configuration

No config file is required. `usagedash login` creates
`~/Library/Application Support/ai-usage-dashboard/config.toml` when it registers the first extra
account. Defaults, then that file, then `USAGEDASH_*` environment variables: an environment value
wins for the settings that have one. The variables are listed in [`.env.example`](.env.example).
None of them are secrets.

```toml
port = 8787
poll_interval_seconds = 300 # minimum 60, maximum 86400
backfill_days = 35          # 0 through 3650; the first collection's file-age cutoff
warn_percent = 75
critical_percent = 90       # 0 < warn_percent < critical_percent <= 100
expected_accounts_per_provider = 2

[binaries]
codex = "/opt/homebrew/bin/codex"

[[claude]]
config_dir = "~/Library/Application Support/ai-usage-dashboard/homes/claude-work"
mode = "cli"
```

Paths in the file are absolute or start with `~/`. `port`, `poll_interval_seconds`, and the data
directory can also be set with `USAGEDASH_PORT`, `USAGEDASH_POLL_INTERVAL_SECONDS`, and
`USAGEDASH_DATA_DIR`. `backfill_days`, the two percentages, and
`expected_accounts_per_provider` are file settings only.

After editing the config file or a `USAGEDASH_*` override, run `.venv/bin/usagedash agent install`
and then `.venv/bin/usagedash open`. The running agent keeps the settings it loaded at startup,
including the port.

`[[claude]]`, `[[codex]]`, `[[grok]]`, and `[[gemini]]` add logins. Prefer `usagedash login` to
writing those tables by hand. If a file already lists a product's logins on one line, the command
cannot append a table and prints the entry to add to that list. Claude tables use `config_dir`.
Codex, Grok, and Gemini tables use `home`. `mode` is `cli` for a standing login, which lets the
vendor CLI refresh its own session. In `direct` mode the dashboard reads the home's current
credential and does not refresh it. Grok still launches its CLI for quota reads while that access
token has more than five minutes left. The Claude, Codex, and Grok default homes are in direct
mode. Gemini has no default home and no direct mode.

`[binaries]` overrides where `claude`, `codex`, `grok`, and `agy` are found. The Gemini key is
`gemini` and the command is `agy`. The environment variables `USAGEDASH_CLAUDE_BINARY`,
`USAGEDASH_CODEX_BINARY`, `USAGEDASH_GROK_BINARY`, and `USAGEDASH_GEMINI_BINARY` override the file.
After you move a CLI or change one of these, run `agent install` again from a terminal that can see
the new binary. The agent keeps the paths it recorded at install time. A recorded file that has
been removed is looked up by its file name on the agent's checked PATH. When that name is the
release rather than the command, as with Claude's version file and Grok's download, the read uses
`claude`, `codex`, `grok`, or `agy` on that same PATH. The replacement is checked the same way as a path
that is still present. Run `agent install` anyway so the recorded path and the agent's PATH match
the binary you intend.

The server listens on `127.0.0.1` only. There is no setting to bind another address.

## Files on this Mac

| Path                                                                   | What it holds                                                                 |
| ---------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| `~/Library/Application Support/ai-usage-dashboard/`                    | Database `usage.db`, `config.toml`, `homes/`, the page, and the access token. |
| `~/Library/Application Support/ai-usage-dashboard/open-dashboard.html` | The private page `usagedash open` writes. It contains the access token.       |
| `~/Library/Logs/ai-usage-dashboard/`                                   | The agent log, rotated at 1 MB with three backups.                            |
| `~/Library/LaunchAgents/com.<user>.ai-usage-dashboard.plist`           | The launchd agent. `<user>` is the macOS account name.                        |

The page file and the token are owner-only. Do not copy `open-dashboard.html` to another machine or
another account. Deleting `access-token`, then running `agent install` and `open`, issues a new
token. Programs running as you can read the token and the database.

## Upgrade

`usagedash version` prints the version of this checkout. The same version is the first line of
`usagedash doctor` and the newest heading in [CHANGELOG.md](CHANGELOG.md). A release is the git tag
`v` plus that version, created after the version is on `main`. The steps below, and what they do to
a running agent and to the database, are in [docs/upgrading.md](docs/upgrading.md).

From the repository directory:

```bash
git fetch origin main
git merge --ff-only origin/main
uv sync
.venv/bin/usagedash version
.venv/bin/usagedash agent install
.venv/bin/usagedash doctor
.venv/bin/usagedash open
```

Do not use `git pull`. A pull can merge history this checkout does not have, and printing the remote
address can expose a credential stored in it. The update prompt under
[Install](#install) checks the remote, a clean tree, and that this checkout has no commits of its
own before it fast-forwards.

`agent install` replaces the running agent. Until it does, the agent keeps running the code it
started with. `open` rewrites the page. A browser reload keeps the previous copy. Your database,
config, standing logins, and logs stay. Version 0.2.0 does not change the database schema. A later
version that does will say so in the changelog and in the upgrade page. Try an unmerged branch
against a scratch `USAGEDASH_DATA_DIR`, not the real data directory.

To stop collection:

```bash
.venv/bin/usagedash agent uninstall
```

That removes the launchd service and keeps the data directory and the logs. Installing again
continues the same database.

## Troubleshooting

**Start with `.venv/bin/usagedash doctor`**, run from the repository folder. It checks the platform,
your settings, the data folder, the `claude`, `codex`, `grok`, and `agy` CLIs, the agent in
launchd, whether the dashboard answers, and who holds the port if it does not. The first line is
the version. Each finding then starts with `ok`, `info`, `WARN`, or `FAIL`, and a `FAIL` names the
command that fixes it. Fix the first `FAIL`, then run doctor again.
When something is wrong it also prints the last lines of the agent's logs. It exits 1 if anything
failed. It never starts, stops, installs, or removes anything and creates no files. Like every
command that reads your config file and the agent's property list, it makes them owner-only if they
were readable by other accounts.

The usual causes, by what you see:

- **`uv: command not found`.** Install uv (`brew install uv`, or the
  [uv instructions](https://docs.astral.sh/uv/getting-started/installation/)), open a new terminal,
  and run `uv sync` again.
- **`uv sync` cannot find Python 3.13.** Run `uv python install 3.13`, then `uv sync` again.
- **`usagedash: command not found`.** The command lives in the repository's own environment. Run
  `.venv/bin/usagedash …` from the repository folder, as every command here is written.
- **A long warning about directories "left out of the agent's PATH".** This is normal and is not why
  anything failed. The agent runs with only the PATH directories that you alone can change, so a
  missing directory, or one another account could write to, is left off. Doctor lists them. It flags
  only the case that matters: a directory that holds `claude`, `codex`, or `grok`. The CLI still starts
  from its recorded path, but anything it starts by name from that directory (a Node-based CLI looks
  for `node`) will not be found. Make that directory writable by you alone, or move the CLI to one
  that is, and run `agent install` again.
- **`agent install` exits 1 with "is installed, but the dashboard is not answering".** The agent is
  registered with launchd and nothing is serving yet. The output says what launchd reports and shows
  the agent's last log lines. The causes are the next three items. Run `doctor` ten seconds later
  to see the current state.
- **The agent started and stopped (`exit code 1`).** The server crashed while starting, and launchd
  tries again after 30 seconds, so it stops the same way until the cause is fixed. The log lines
  doctor prints say why. Fix that, then run `agent install` again.
- **Port 8787 is already in use** (doctor says "Port 8787 is held by …", or "Something other than the
  dashboard answers"). Quit the program it names. Or move the dashboard to another port from 1024 to
  65535: put `port = 8788` in the config file (see [Configuration](#configuration); create the file if
  it does not exist), then run `.venv/bin/usagedash agent install` and `.venv/bin/usagedash open`.
  Doctor suggests a port that is free at that moment. If your shell sets `USAGEDASH_PORT`, that
  variable outranks the file, so change it instead. The agent records the port of the shell that
  installs it, so a port given in one shell's environment alone is lost the next time `agent install`
  runs from another; the config file keeps it.
- **`open` says "nothing answered".** The agent is not running, is still starting, or something else
  holds the port. Doctor tells you which. If you just ran `agent install` and it exited 0, the
  dashboard was answering then, so the agent has stopped since: look at doctor's log lines.
- **The dashboard stopped working after you moved or deleted the repository folder.** The agent runs
  the Python in that folder's `.venv`. Run `uv sync` and `agent install` from where the folder is now.
- **The repository is in Desktop, Documents, Downloads, or iCloud Drive.** macOS can refuse a
  background agent access to those folders, so the agent cannot start. Move the folder, for example
  to `~/Developer`, then run `uv sync` and `agent install` there.
- **The header says "Waiting for the first collection".** The first collection runs when the agent
  starts and then about every five minutes. If it stays there, `.venv/bin/usagedash collect` runs one
  now and prints each source's outcome.
- **A card says "No data", or Data sources lists a warning or an error.** `collect` prints each source
  as `account`, `quota`, and `tokens`. "not logged in" means that CLI has no signed-in account on this
  Mac: sign in with the vendor CLI as usual, or add the account with `usagedash login`. A source that
  names a missing or unsafe executable is the CLI problem doctor lists under the vendor CLIs.
- **Doctor says "the recorded … is gone; the agent uses …".** A CLI was upgraded or moved after the
  agent was installed, as a Homebrew cask upgrade does. The agent still works: it finds the CLI by name
  on its own PATH. Run `agent install` to record the current file and clear the warning.
- **Doctor says the property list "cannot be trusted".** Another account could change it, or it is a
  link. `agent install` stops at the same error, so run `.venv/bin/usagedash agent uninstall` first. It
  removes that property list without starting it. Then run `agent install`.
- **"Claude Code reported no plan limits for this login".** See [Add an account](#add-an-account).
- **You changed a setting and nothing changed.** The running agent keeps the settings it started
  with. Run `agent install`, then `open`.
- **The browser shows the page from before an update.** Run `open` again. A reload keeps the old copy.

If doctor does not point at the cause, open an issue with the bug template and paste doctor's whole
output. It shows your home folder as `~` and replaces email addresses and text that looks like a
credential in the log lines it quotes, but that screen is a net and not a guarantee, so read the
output first and remove anything you would not share. Never paste `open-dashboard.html`, the access
token, session files, or keychain contents.

## Security

Readings, labels, and the database stay under
`~/Library/Application Support/ai-usage-dashboard` on this Mac. This project has no account of its
own and no server that receives them.

The server accepts connections on `127.0.0.1` only. The page proves each request with the access
token and checks the dashboard's signature on each answer. The token stays in the private page file.
It is not put in the browser's storage, a cookie, a URL, or a command argument, and the page does
not send it on the wire. Account credentials stay in the vendor CLIs. The dashboard does not copy a
working credential into its own store.

One request leaves this Mac for a host that is not a vendor's own, and only when you ask for it:
**Check rates** and `usagedash rates update` send Firecrawl the addresses of three public pricing
pages and your Firecrawl key. Nothing about an account, a token count, or a cost is sent. The key is
an item in the login keychain; it is not in the config file or the database.

A config file or data directory that another macOS account could replace is refused. A standing home
that another account could change is refused, because the vendor CLI reads its configuration from
there.

The design of the page token, and the rate assumptions behind the retail cost, are recorded in
[docs/known-limitations.md](docs/known-limitations.md). Notes for people changing the code are in
[CLAUDE.md](CLAUDE.md).

## Development

```bash
uv sync
npm ci
.venv/bin/python -m pytest --cov=usagedash --cov-branch
.venv/bin/ruff check src tests
.venv/bin/ruff format --check src tests
.venv/bin/mypy
npm test
npm run format:check
npx playwright install chromium
npm run test:browser
```

`npm test` runs the page scripts with `node --test`. The page has no build step and no runtime
dependencies. After a Python change, run `agent install` so the loaded agent picks it up. After a
static-file change, run `open` again.

The automated tests do not complete a live vendor sign-in. `usagedash login` is still the way to add
an account.

Browser tests run the actual page against synthetic accounts and a signed demo API. They never read
your vendor logins or usage database. To regenerate the light and dark README screenshots, run
`npm run screenshot`. Node.js 22 or newer is needed only for development; everyday use needs Python.

The provider interfaces are undocumented and can change with a vendor CLI update. This is an
independent community project. Report compatibility problems using the bug template, with CLI
versions and no credentials or session files.

## License

[MIT](LICENSE). To report a vulnerability, see [SECURITY.md](SECURITY.md). To propose a change, see
[CONTRIBUTING.md](CONTRIBUTING.md).
