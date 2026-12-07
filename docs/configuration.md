# Configuration

No config file is required to track the working Claude, Codex, and Grok logins.
`usagedash login` creates
`~/Library/Application Support/ai-usage-dashboard/config.toml` when it registers the first extra
account.

Precedence is built-in defaults, then that file, then `USAGEDASH_*` environment variables. An
environment value wins for the settings that have one. The variables are listed in
[`.env.example`](../.env.example). None of them are secrets.

After editing the config file or a `USAGEDASH_*` override, run
`.venv/bin/usagedash agent install` and then `.venv/bin/usagedash open`. The running agent keeps
the settings it loaded at startup, including the port.

## Settings

| Setting                          | Default                                            | Bounds                                       | Environment variable              |
| -------------------------------- | -------------------------------------------------- | -------------------------------------------- | --------------------------------- |
| `port`                           | 8787                                               | 1024–65535                                   | `USAGEDASH_PORT`                  |
| `poll_interval_seconds`          | 300                                                | 60–86400                                     | `USAGEDASH_POLL_INTERVAL_SECONDS` |
| `backfill_days`                  | 35                                                 | 0–3650                                       | none; file only                   |
| `warn_percent`                   | 75                                                 | `0 < warn_percent < critical_percent <= 100` | none; file only                   |
| `critical_percent`               | 90                                                 | same constraint                              | none; file only                   |
| `expected_accounts_per_provider` | 2                                                  | 1–20                                         | none; file only                   |
| data directory                   | `~/Library/Application Support/ai-usage-dashboard` | absolute, or `~/`                            | `USAGEDASH_DATA_DIR`              |
| config file                      | `config.toml` inside the data directory            | absolute, or `~/`                            | `USAGEDASH_CONFIG`                |

`backfill_days` is the age cutoff for session files on the first collection. It stays put after
that, so a file modified later is still read. `expected_accounts_per_provider` only draws empty
placeholder cards.

The server listens on `127.0.0.1`. There is no setting to bind another address.

```toml
port = 8787
poll_interval_seconds = 300
backfill_days = 35
warn_percent = 75
critical_percent = 90
expected_accounts_per_provider = 2

[binaries]
codex = "/opt/homebrew/bin/codex"

[[claude]]
config_dir = "~/Library/Application Support/ai-usage-dashboard/homes/claude-work"
mode = "cli"
```

Paths in the file are absolute or start with `~/`.

## Logins

`[[claude]]`, `[[codex]]`, `[[grok]]`, and `[[gemini]]` add logins. Prefer `usagedash login` to
writing those tables by hand. If a file already lists a product's logins on one line, the command
cannot append a table and prints the entry to add to that list.

Claude tables use `config_dir`. Codex, Grok, and Gemini tables use `home`. `mode` is `cli` for a
standing login, which lets the vendor CLI refresh its own session. In `direct` mode the dashboard
reads the home's current credential and does not refresh it. Claude and Codex then call the
vendor usage endpoint with that token. Grok in direct mode still launches its CLI for the quota
read while the access token has more than five minutes left. The three default homes are in
direct mode. Gemini has no default home and no direct mode. A `[[gemini]]` table with
`mode = "direct"` is refused.

## Vendor CLIs

`[binaries]` overrides where the commands are found. The environment variables override the file.
`usagedash agent install` records the resolved paths in the agent's environment, so the agent
keeps using those binaries until you install it again.

| Tool   | Config key | Environment variable      | Usual location when unset   |
| ------ | ---------- | ------------------------- | --------------------------- |
| Claude | `claude`   | `USAGEDASH_CLAUDE_BINARY` | `~/.local/bin/claude`       |
| Codex  | `codex`    | `USAGEDASH_CODEX_BINARY`  | the command `codex` on PATH |
| Grok   | `grok`     | `USAGEDASH_GROK_BINARY`   | `~/.grok/bin/grok`          |
| Gemini | `gemini`   | `USAGEDASH_GEMINI_BINARY` | `~/.local/bin/agy`          |

The Gemini key is `gemini`. The command it runs is `agy`.

After you move a CLI, run `agent install` again from a terminal that can see the new binary. A
recorded file that has been removed is looked up by its file name on the agent's checked PATH.
When that name is the release rather than the command, as with Claude's version file and Grok's
download, the read uses `claude`, `codex`, `grok`, or `agy` on that same PATH. Run `agent install`
anyway so the recorded path and the agent's PATH match the binary you intend.

## Files on this Mac

| Path                                                                   | What it holds                                                                    |
| ---------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| `~/Library/Application Support/ai-usage-dashboard/`                    | Database `usage.db`, `config.toml`, `homes/`, the page, and the access token.    |
| `~/Library/Application Support/ai-usage-dashboard/open-dashboard.html` | The private page `usagedash open` writes. It contains the access token.          |
| `~/Library/Logs/ai-usage-dashboard/`                                   | The agent log `usagedash.log`, rotated at 1,000,000 bytes with three backups.    |
| `~/Library/LaunchAgents/com.<account>.ai-usage-dashboard.plist`        | The launchd agent. `<account>` is the macOS account name from the user database. |

The page file and the token are owner-only. Keep `open-dashboard.html` on this Mac, for this
account: it holds the current access token. Deleting `access-token`, then running
`agent install` and `open`, issues a new token. Programs running as you can read the token and
the database.
