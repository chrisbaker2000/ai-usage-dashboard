# AI usage dashboard

Local dashboard for quota windows, reset times, and token usage for the Claude, Codex, Grok, and Gemini
subscription accounts signed in on this Mac. Python 3.13 package `usagedash` + SQLite + a static page,
run by a launchd agent on `127.0.0.1:8787`. Reader docs: `README.md` and `docs/README.md`. Accepted
behavior: `docs/known-limitations.md`.

When a change alters behaviour, setup, commands, configuration, architecture, or what is available
versus planned, update the page named in the table at the top of `docs/development.md`. Keep this
file as the decision record. Do not paste the guides into it.

## Commands

```bash
uv sync
.venv/bin/python -m pytest --cov=usagedash --cov-branch
.venv/bin/ruff check src tests && .venv/bin/ruff format src tests
.venv/bin/mypy                                             # strict
npm test                                                   # page scripts (node --test, no dependencies)
prettier --write src/usagedash/static tests/js package.json
.venv/bin/usagedash collect
.venv/bin/usagedash status
.venv/bin/usagedash serve
.venv/bin/usagedash open
.venv/bin/usagedash doctor
.venv/bin/usagedash version
.venv/bin/usagedash login claude --name work
.venv/bin/usagedash rates set-key                          # store the Firecrawl key in the login keychain
.venv/bin/usagedash rates update                           # fetch the vendors' rates; `rates reset` undoes it
.venv/bin/usagedash agent install
.venv/bin/usagedash agent uninstall
.venv/bin/usagedash agent status
```

After changing Python code, restart the running agent: `.venv/bin/usagedash agent install`.
After changing static files, run `.venv/bin/usagedash open` again: the page file it writes carries the
stylesheet and the modules inline, so a browser reload alone keeps the old copies.

## Layout

| Module                                 | Responsibility                                                                                      |
| -------------------------------------- | --------------------------------------------------------------------------------------------------- |
| `config.py`                            | Settings: defaults ← TOML ← env. Default homes tracked (Gemini has none); `[[tool]]` adds logins    |
| `providers/{claude,codex,grok}.py`     | Direct-mode sources: read the CLI's live credential, never modify it; Grok usage via its CLI reader |
| `providers/{claude,codex,grok}_cli.py` | CLI-mode sources for standing logins: ask the vendor CLI in that home                               |
| `providers/gemini_cli.py`              | Gemini standing logins: one `agy -p /usage` run per read; identity from that run's own log          |
| `home_keychain.py`                     | A standing home's own macOS keychain, for a CLI that stores its login under a fixed keychain name   |
| `rpc.py`                               | JSON-lines child-process client used by CLI mode                                                    |
| `scanners/`                            | Token usage from local session files (incremental, idempotent per file)                             |
| `collector.py`                         | One cycle: read quota → record who is logged in → scan tokens. Per-source isolation, 429 backoff    |
| `projection.py`                        | Pure logic: window state, reset roll-forward, pace, stay/switch/wait advice                         |
| `tokens.py`                            | Hourly rows → chart buckets in the viewer's time zone                                               |
| `pricing.py`                           | Published short-prompt API rates and the microdollar cost of a model row                            |
| `rate_pages.py`                        | Pure readers: one vendor pricing page as markdown → that vendor's rates, or a schema error          |
| `rate_updates.py`                      | Fetch the pricing pages through Firecrawl on request, store what they state, report what changed    |
| `api.py`                               | FastAPI app, security checks, background collection loop                                            |
| `access.py`                            | The access token, challenge-bound request and answer signatures, the body seal, and the page file   |
| `validation.py`                        | Shared strict pydantic base, field types, and safe provider-schema error translation                |
| `private.py`                           | The one definition of owner-only directories and files; everything in the data directory uses it    |
| `errors.py`                            | Typed errors. Anything a user can cause surfaces as a `UsageDashError`, never a raw exception       |
| `standing.py`, `agent.py`, `cli.py`    | Standing-login setup, launchd agent, command line                                                   |
| `doctor.py`                            | `usagedash doctor`: read-only checks that each say what is wrong and the command that fixes it      |
| `executables.py`                       | Shared no-open executable trust checks and child PATH/cwd resolution                                |
| `static/`                              | Vanilla JS page, ES modules, no build step; render-only, all decisions are made server-side         |
| `static/{format,access,latest}.js`     | The page's pure logic (chart measures included), unit tested in `tests/js/`; `app.js` renders       |
| `static/{failures,rename}.js`          | Also pure and unit tested: one failure per source; the rename as one operation at a time            |

## Decisions (do not re-litigate without new information)

- **Never refresh or copy a CLI's credential.** Refresh tokens rotate; refreshing from outside logs the
  CLI out. Direct mode reads the live access token read-only; CLI mode lets the vendor CLI authenticate.
- **Standing logins use CLI mode**, each in its own home under the data directory. All four vendor
  CLIs expose a no-model-call read: Claude `get_usage` control request, Codex `account/rateLimits/read`,
  Grok `grok usage --json` (verified 2026-12-02 on grok 2.0.6; through grok 1.0.46 the read was
  `_x.ai/billing`, which 2.0 does not implement), and
  Antigravity `agy -p /usage` (verified 2026-10-29 on agy 1.4.10).
- **A Claude answer without its `limits` list is read from the fixed fields and `model_scoped`**
  (`claude._windows_from_legacy_fields`). Both paths use `claude._weekly_scoped`. A `model_scoped`
  entry is dropped only when a fixed field states the same limit; entries that share a key are all
  kept and suffixed. An answer that says limits are available and sends none is a
  `ProviderRequestError`, not a schema error.
- **Working logins stay in direct mode.** CLI mode in `~/.claude` runs every user hook on each poll.
  Grok's direct source takes usage only from its CLI reader (`grok.GrokSource`), and only while the
  credential that CLI would refresh passes `validation.AccessToken` and is unexpired
  (`grok._token_is_valid`), so that CLI has nothing to refresh. When the auth file holds a Cursor
  hub session (`cursor::`, `grok.cursor_hub_session`), that session's token is the one checked, even
  if the xAI access token has expired: `grok usage` does not refresh the xAI credential while the
  hub token is valid (grok 2.0.6, 2026-12-02). With no hub session, the xAI token is the one that
  must be unexpired, because that is the credential an older CLI refreshes. A hub read that cannot
  see the auth file is not "no hub": it is `CredentialUnavailableError` and the CLI is not started.
  A `cursor::` entry is
  not a Grok account (`grok.current_auth_entry` skips it before validation). While that session is
  what authenticates `grok usage`, the account is whoever `grok whoami --format json` names
  (`grok_cli._account_from_whoami`), which can be a different person from the xAI member left in
  the same file (grok 2.0.7, 2026-12-02). The whoami user id is stored, and an account already
  known by that email keeps its row (`db._rekey_grok_account_known_by_email`). A home with no hub
  session has no current login (`GrokCliSource.current_identity`); a usage read is stored under
  the xAI member only when that absence is confirmed before and after the read. A hub that cannot
  be read, or whose token the CLI would refresh, is not reported as that member
  (`GrokSource._account_the_reader_names`). A login that was recorded and never measured is left
  off the page once no source still has it (`projection._keeps_its_card`). The Cursor hub identity
  stored before that skip is that case. An expired token the CLI would refresh is
  `CredentialExpiredError` until Grok is next used.
- **A Grok quota read runs its background service in a private directory.** `grok usage` and
  `grok whoami` start a short-lived agent host. When `GROK_HOME` is the account home, that host
  seeds every stored session, takes the MCP lease, and on exit closes the local sessions
  (grok 2.0.7, 2026-12-04). The quota child sets `GROK_HOME` to a private directory under the data
  directory (`grok_cli.quota_state_directory`), `GROK_AUTH_PATH` to that account's `auth.json`, and
  turns off hosted MCP, the session registry, and the scans of other tools' MCP servers, sessions,
  and hooks (`grok_cli.quota_environment`). The auth file is read in place and not copied.
  `usagedash login grok` still uses the account home (`grok_cli.cli_environment`). Verified on grok
  2.0.7: the private service seeds no sessions, reports hosted MCP off because of the environment,
  and leaves the account home's auth file, MCP auth store, and session registry unchanged.
- **One collection at a time, across processes.** `collector.lock` in the data directory is held with
  `flock` for the whole cycle; the agent and a manual `usagedash collect` would otherwise both add the
  same tokens, because scanners read positions and store usage in separate transactions.
- **One initialization at a time, across processes.** `Database.initialize` holds an exclusive `flock`
  on the data directory itself (no lock file) until the journal mode is set. `PRAGMA journal_mode = WAL`
  on a new database upgrades a read lock, and SQLite does not apply the busy timeout to that: with
  another starter inside its schema transaction it failed at once with "database is locked", in about
  one of twenty concurrent first starts. Do not move the pragma out from under the lock.
- **A reading older than the account's newest stored reading is dropped whole**, windows and facts.
- **Advice makes definite claims only from current readings.** An account that is not being read may
  have been used since, so it can earn `VERIFY` but never `SWITCH`, and an active account without a
  current reading gets `UNKNOWN`, not a headroom figure (`AccountView.is_confirmed`).
- **`usagedash login` registers after a successful sign-in**, never before, so a failed sign-in
  adds no registered login and does not restart the agent. agy has no login command and exits 0
  when quit before signing in, so a Gemini sign-in counts only once the home's keychain holds the
  agy item (`standing._refuse_a_gemini_session_that_stored_no_login`). The prepared home and lock file may
  remain; a retry still ends with the login in the config. The running agent is
  restarted only when it serves this same data directory and config file (`cli._same_dashboard`,
  both through `paths.same_directory`, so another spelling of one directory matches). The port is
  not part of that match and stays the one the agent was installed with. The look at what is
  installed and the restart are one step under the installation lock (`cli._login` holds
  `agent.holding_installation_lock` and calls `agent.kickstart_if_loaded`, which does not take the
  lock: a second flock on the same file can deadlock). An agent installed for another data
  directory or config file is left as it is; the command says to run `usagedash agent install`
  again before that agent will read the login. A service launchd still lists after its property
  list has gone is reported, not restarted: there is nothing to compare it with, and it may be any
  dashboard.
  A directory another account can replace above a standing home, the config file, or the data
  directory is refused (`private.ensure_no_ancestor_lets_another_account_replace`), and so is a standing
  home that already exists and another account could write to, or holding an entry another account
  could change, left as it is (`standing.prepare_home`, `private.what_lets_another_account_change`):
  the vendor CLI reads its configuration, hooks included, from there. `usagedash open`
  asks `GET /healthz` before it writes the page. The walk, that probe's limits, and the checked
  config read are in Gotchas. Registration makes a file that check accepts owner-only
  (`standing._config_content`).
  Registration (`standing.register`) holds `config.toml.lock`, reloads, and replaces the file whole.
  An interrupt removes the new file and leaves the config as it was. The replacement must contain the
  login. A one-line list of logins cannot take a `[[tool]]` table (`standing.ensure_registrable`).
  A home already listed in direct mode is refused (`standing.is_registered`). A listed path is this
  home when `standing._stored_as_this_home` says so (`paths.directory_identity`, then
  `paths.same_directory`, including a missing component or a file). The hand-added entry is split on
  line feeds only, not with `str.splitlines`. `standing.sign_in_and_register` holds that lock from a
  fresh read through `_register_locked`. A missing file holds nothing: the reload then comes from the
  environment alone (`load_settings(file_may_be_absent=True)`), so a login or a `[binaries]` override
  from a file since removed is not acted on. A lookup that cannot examine the file is a ConfigError
  (`standing._config_file_is_present`, `os.lstat`, not `os.path.lexists`).
  The check under the lock runs before the vendor CLI. Claude's keychain item is the listed spelling
  (`standing.login_environment`). A listed `account_file` is found where polling finds it and must
  be that home's `.claude.json` as stored (`standing._refuse_claude_account_file_the_sign_in_will_not_write`).
  A listed spelling of the home, for any tool, and the directory of a listed `account_file` are
  refused when another account could make them lead elsewhere, by an entry on the way it could
  replace or retarget, and when they pass through a link this account owns; the refusal names the
  path to list (`private.ensure_no_other_account_can_redirect`, from `standing.is_registered`). A
  link as the listed `account_file`, wherever it is, is refused.
- **Reauthentication preserves verified vendor output links** (`standing._checked_vendor_output_link`).
  The link must belong to this account. Claude's `debug/latest` may resolve only to a regular file
  directly inside its private debug directory; a safely missing log is accepted. The complete link
  chain, target ancestry, ownership and ACLs are checked. Codex's `tmp/arg0/*/apply_patch`, `applypatch`
  and `codex-execve-wrapper` may target only checked executable regular files; execute-only binaries
  use the shared no-open checks. agy's `.gemini/antigravity-cli/cli.log` gets the same checks as
  `debug/latest`, into its own `log` directory (`standing._VENDOR_LOG_LINKS`). All other links,
  including credential/configuration redirects, remain refused. Unsafe or unexaminable targets stop
  sign-in before config changes. These layouts were verified through metadata only; interactive
  isolated sign-in is still unverified.
- **A source and a scan store one resolved directory** (`paths.directory_identity`). Codex, Grok, and
  Gemini keep that path as the home, and each scanner keeps it as the directory it reads. The stored name
  is the directory entry's, so the next run configured as `home/../home`, through a symbolic link,
  or with only the letter case changed keeps the source id, the cursors, and the login. A second
  listing that reaches that home through a missing component or a file is refused. Claude's source
  id is the resolved `config_dir`; the stored config is not rewritten, so
  `ClaudeSourceConfig.is_default_home` still keeps the default `~/.claude` from being passed as
  `CLAUDE_CONFIG_DIR`.
- **A vendor CLI child inherits none of its own vendor's variables** (`rpc.child_environment`):
  `CLAUDE*`/`ANTHROPIC_*`, `CODEX_*`/`OPENAI_*`, `GROK_*`/`XAI_*`, and for agy `AGY_*`/`ANTIGRAVITY_*`/
  `CLOUDSDK_*`/`GCLOUD_*`/`GEMINI_*`/`GOOGLE_*`/`JETSKI_*`, dropped by prefix for reads and for the
  interactive login alike. Each CLI takes a credential or another home from such a variable ahead of
  the login in the home it is pointed at, and the identity is read from that home (for Gemini, from
  what that run logged as signing in with that home's login).
- **A Claude keychain item is named by service and account** (`credentials.KeychainItem`,
  `claude.keychain_account`). Claude Code reads its login with
  `security find-generic-password -a "$USER" -s <service>` (2.1.294, 2.1.295), and `security` given
  the service alone returns whichever matching item it finds first. The account is the user database's name, never `USER`, and every
  Claude child, reads and `usagedash login` alike, runs with `USER` set to it
  (`claude_cli.cli_environment`). On 2026-10-08 a sign-in from a shell with `USER=unknown` filed a
  standing login under `acct="unknown"`, where the agent's reads never looked, and left a second
  `Claude Code-credentials` item that the service-only lookup then returned in place of the real one.
  Do not drop `-a` or let an inherited `USER` reach a Claude child.
- **`agent install` prepares before it stops anything, and puts back what it replaced.** The plist is
  written first. A failed or interrupted stop or start restores it (`agent._put_back`). If launchd was
  not asked (`agent._Replaced.launchd_was_asked`), only the file is touched. If it was, whatever it
  lists under the label is removed and waited for, and only then is the previous agent started. The
  interrupt is raised again afterwards.
  Install and uninstall share `agent._stop`, which checks a nonzero `bootout` result immediately: an absent service permits installation
  to continue; a loaded service or failed inspection raises into rollback. Only an accepted stop
  enters the unload polling loop. This avoids repeated 45-second waits after a rejected request.
- **`agent install` returns only once the dashboard answers, or says why it did not**
  (`cli._wait_until_answering`). `launchctl bootstrap` returns as soon as launchd has the service, before
  Python has imported anything, so an install that stopped there reported "Installed" for an agent that
  crashed on start or lost the port (a friend's install did, with only `open` failing afterwards). The wait
  polls `/healthz` for `INSTALL_READY_WAIT_SECONDS` and ends at once on a run launchd lists as failed
  (`agent.ServiceState.last_run_failed`), since launchd would not start it again for
  `RESTART_THROTTLE_SECONDS`. Not answering exits 1 and prints `doctor.render_agent_failure` to standard
  error. **It does not roll the agent back**: the new agent stays installed and launchd keeps restarting it,
  because a slow start can still come up and a rollback would hide the log the user needs. An old process
  that answers `/healthz` satisfies the wait; `doctor` names a port holder that is not the agent.
- **`doctor` starts, stops, installs, and creates nothing, and one check never hides another.** The one
  change it can cause is the one every command that reads settings or the property list causes: those reads
  go through `private.read_file_only_owner_can_change`, which makes an owner-owned file that others can
  read owner-only (`tests/test_diagnostics.py` locks it). A separate reader that leaves modes alone was
  weighed and not built: it threads a flag through `load_settings` and the property list path, and the
  tightening is hardening, not a symptom a diagnosis should preserve. An untrusted property list is a
  `FAIL` and launchd is still asked, so a loaded or crashed agent keeps its pid and exit status in the
  report. Every check returns `Finding`s; an error
  this package raised becomes a `FAIL` with its message, anything else is reported by type, and
  `doctor._guarded` makes that true of every group of checks: one that raises an exception it does not
  handle is a `FAIL` naming only the exception's type (never its message, which can carry what a CLI or a
  file supplied), and every other check still runs. A vendor CLI whose resolution raises `OSError` is a
  warning for that CLI alone. The agent snapshot has the same boundary (`doctor._agent_view`) and, when it
  raises, is `UNKNOWN` and never stopped, so this shell's settings do not stand in for an agent that was
  not examined; the two settings loaders do too (`cli._settings_outcome` returns a `ConfigError` naming only
  the type for anything that is not this package's own error). The data directory must also be writable and
  searchable by this account (`os.access`), because the database's journal lives there: a folder with no
  other problem and no write bit would otherwise read "safe to use". It runs
  before settings are loaded (like `status` and `agent uninstall`), so invalid settings are a finding
  and the agent checks still run. The port, the data directory, and the vendor CLIs checked are the installed
  agent's (its plist pins the CLIs), not this shell's; only the PATH check asks what an install from this
  shell would do. The data directory is checked as install requires it, a real folder this account owns, not
  only by its ancestors: `ensure_no_ancestor_lets_another_account_replace` skips the last entry. A CLI passes
  only if the collector's own resolution accepts it (`executables.checked_command`, against the PATH the plist
  records, or this shell's when nothing is installed, with the vendor command as the fallback name) and the
  result is also an existing, executable file, which that check does not require. Diagnose by calling what
  the runtime calls, not by restating its rules: a pin whose file a Homebrew cask upgrade removed still works
  through the fallback, and a rule-by-rule copy called it missing. Resolution's own log record is silenced
  for the report (`doctor._logging_silenced`). **A `FAIL` must name a next step** (`Finding.__post_init__`
  refuses one that does not), and a remedy must be one this package's own commands can carry out: an
  untrusted property list is cleared with `agent uninstall`, because `agent install` reads the same
  property list through the same trust check and stops at the same error (when the file is unsafe, not
  merely unreadable). Settings the installed agent recorded that no longer load are corrected and
  installed again, not uninstalled: the remedy follows the error's type (`AgentError` or `ConfigError`),
  never its text. When they cannot be read, the port, data directory, and CLIs are not checked at all,
  because this shell's would describe another installation. Doctor applies the config-directory guard
  `agent install` applies first (`cli._shell_settings_as_install_sees_them`), so "settings load" is not
  claimed for a directory install would refuse.
  **Attribution goes through two types, not ad hoc branches.** What doctor may claim about the agent's
  process is `agent.AgentStatus`, decided in one place, `ServiceState.status`, which `agent status`, the
  install wait, and doctor all follow: `RUNNING` needs a pid; `STOPPED` only when launchd stated a state
  other than running and named no process; launchd unreachable, a listing that does not say, or a state of
  "running" with no readable pid is `UNKNOWN`, and no message may say "not running" for it. How the process
  seen holding the port relates to it is `doctor.Relation`; nobody seen is `UNKNOWN`, never "another
  program", because `lsof` shows only this account's processes and can fail. An unknown never counts as
  evidence for either side, so a healthy answer is `OK` only when the holder is positively the agent: a
  running agent with a holder nobody could see is a warning. This shell's settings stand in for the agent's
  only when nothing is installed at all (no property list and nothing loaded); an agent loaded without its
  property list is not diagnosed with this shell's port. The installed agent's settings are loaded through
  the guard `serve` applies to its own config directory (`cli._installed_settings_as_serve_sees_them`).
  **The report as a whole obeys one invariant: a report with no failure has established that the dashboard
  answers**, so "working" can never rest on a skipped port check. It is enforced once, at the end of
  `diagnose` (`doctor._health_not_checked`), and not left to each path: the property list and launchd are
  read at different moments, and an install that finishes between the reads leaves the settings saying
  nothing is installed while the agent view says one runs, which skipped the port check with no failure of
  its own. A loaded agent with no property list is
  therefore a `FAIL`, not a warning (nothing says which port it serves), an unreachable launchd is not
  taken for "nothing installed", and a remedy never points at another finding ("fix it above"), because
  that finding may have none. `test_a_report_without_a_failure_has_established_that_the_dashboard_answers`
  runs 224 combinations of launchd outcome, property-list state, shell settings, health result, and
  holder; re-introducing either rule's bug fails it on exactly its own cases. Log lines are screened
  before they are printed (`doctor.screen_for_sharing`) because the output is meant to be pasted publicly.
  The names are `authorization`, `secret`, `token`, `cookie`, `credential`, `pass` + `word`/`wd`/`phrase`,
  and `api`/`access`/`private` + `key`, each with an optional underscore, hyphen, or space between its
  words (`API Key` was missed once); `scheme://user:password@` userinfo is replaced too
  (`doctor._URL_CREDENTIALS`). There is no exemption for a remainder that looks like an exception type:
  one was tried (a case-sensitive lookahead for a bare `...Error`) and a review showed `password:
ValidError` passing it, because a type name cannot be told from a value by its shape. Its cost is that
  a reason after a path holding a credential word, such as `1password-mcp: PermissionError`, is replaced.
  That is accepted and recorded in `docs/known-limitations.md`; do not bring the exemption back.
  After a credential-looking name the whole rest of the line is replaced and neither the value's syntax nor
  the name's shape or length is parsed (the text before the separator has no limit, so `password[0]=`,
  `DB_PASSWORD=`, and a long dotted field name all match; a 64-character allowance was tried and a review
  showed a 70-character name passing it): four review rounds in a row found a syntax the previous
  patch missed (a scheme plus a credential, an escaped quote, an index on the name, a long name). A log
  line longer than the window is reported as too long, never shown cut (`doctor.tail_lines`): the cut end
  may have lost the credential name that says its value is one. The screen reads no line longer than
  `MAX_SCREENED_LINE_CHARACTERS` (4096): it is replaced whole by a note of its length. Six of sixteen
  adversarial shapes were quadratic (the credential-name, email, URL-userinfo, and scheme patterns each
  rescan from every start), and bounding the input is the close for the class; rewriting four patterns would
  only wait for the fifth. The test is clock-free: every shape one character over the cap must be the note.
  The agent snapshot has a boundary around each of its two reads (the property list, launchd), so an
  unexpected error in one neither skips the other nor replaces the earlier, more specific finding, and one
  around the whole (`_agent_view`). Untrusted text is split on `\n` only
  (`tail_lines`, `_loopback_holder`), never with `str.splitlines`, which also splits on `\v`, `\f`, the
  `\x1c`-`\x1e` separators, `\x85`, and U+2028/9 and so put `password=` and its value on different
  "lines" before the screen saw them. The data directory is checked for who can look at it as well as who
  can change it (`private.what_lets_another_account_look`: any group or other bit, or any ACL entry, is a
  warning that names `agent install`, which makes it owner-only again); "safe to use" claims both. A nonzero `lsof` exit is no answer
  (`doctor.port_holder`), and `doctor.path_findings` also asks what `agent install` would refuse for the
  required `security` helper (`agent.helper_problems` → `executables.required_helper_problems`, which
  calls `with_required_helpers(..., change_nothing=True)`: the one function install runs, so the two
  cannot disagree; a first version restated its checks and a review found three cases it missed: an unsafe
  entry beside the link, a data path holding the PATH separator, and a folder that does not exist yet).
  `doctor._vendor_finding` likewise runs `execution_environment` (the PATH screen) and then
  `checked_command`, as `rpc.JsonLineProcess` does, so a PATH directory the collector discards does not
  supply a CLI in the report either. `test_install_refuses_exactly_what_the_check_reports` runs both modes
  on each scenario and fails if their messages differ. That check is about a fresh install from this
  shell. The installed agent prepares its own helper from its own recorded PATH and its own data directory,
  and may differ from this shell in both, so `doctor.agent_helper_findings` asks the call its collector
  makes: `execution_environment` with the served data directory as `helper_directory`, in the same
  `change_nothing` mode (macOS only, where helpers are prepared). The PATH the collector screens
  (`executables.screened_path`, which `execution_environment` applies to every child) is asked the same way:
  `doctor.agent_path_findings` lists what it discards from the installed agent's recorded PATH, with one
  builder (`doctor._omission_findings`) shared with the shell's own PATH check, because a pinned CLI still
  found by its recorded path says nothing about the tools it starts by name from a discarded directory. The
  `chmod` remedy for a CLI without the execute bit is quoted for a shell and offered only for a file this
  account owns (`doctor._make_executable_fix`). These previews of install and of the collector are advisory
  and never gate the "working" verdict; two known divergences (the helper preview judges the data directory
  before install makes it private; the installed-PATH check attributes a CLI by the first match on the
  recorded PATH) are accepted in `docs/known-limitations.md`, not missing checks. The whole rendered
  report is screened, not only the log lines it quotes, because it also echoes settings values and paths.
  Every finding field is also made one printable line when the report is formatted (`doctor._single_line`):
  a path or message this package did not write can carry a newline, which would add a line of the report
  that nothing produced (a forged `Result:` verdict), or an escape byte that drives the terminal. The install
  wait checks its deadline before every probe (`cli._wait_until_answering`), so no probe starts at or after
  it; a step already running is not cut short, which is why the docs say "about 20 seconds". `test_no_value_syntax_lets_a_secret_survive_the_screen_after_a_credential_name`
  is the list a change must keep passing; add the next syntax there, not a new branch in the regex. `TestNothingIsClaimedThatTheEvidenceDoesNotAllow`
  runs every combination (7 agent states, 3 holders, 6 health results) against stated invariants. Seven
  review rounds on branch-by-branch logic each found the next unknown input; the table and that test are
  the close for the class, and a mutation of either rule fails it. A holder is a listener the loopback
  address reaches (`127.0.0.1` or `*`, from `lsof -Fpcn`); one bound to another interface is not. Two
  different processes that both qualify are no holder at all (a connection reaches only one of them and the
  output does not say which), so neither is blamed or cleared; one process listening twice is one holder.
  The health request runs before the holder lookup, so a refusal and a holder seen afterwards are
  contradictory evidence (a program began listening between them): that is its own failure, "refused the
  health request, but something is listening on it now", and "nothing is listening" is claimed only when
  no holder was seen. The state matrix asserts it for every combination.
  The log section covers launchd's standard output and standard error and the server's own log, each tail
  shown once. The README prompts are locked by `tests/test_readme_prompts.py` (an existing checkout is
  verified before it is pulled, and doctor runs after every install whatever its exit status was). Each
  prompt compares the checkout's remote silently (`[ "$(git remote get-url origin)" = <address> ]`, exit
  status only): a remote can carry a credential, and printing it would put it in the agent's transcript
  against the prompts' own rule. A real `git` with a synthetic credential in the remote proves it in the
  tests. A missing data directory is checked for whether its nearest existing folder can be written to
  (`doctor._missing_data_directory_finding`), because the ancestry walk only asks whether another account
  could replace a level. Each
  prompt's exact text is also locked by a SHA-256 digest there (`PROMPT_DIGESTS`): a list of forbidden
  commands can never be complete, so editing a prompt, or appending anything to it, fails a test until a
  person has read the new text as the agent will and set the digest on purpose. The failure message prints
  the new digest. What the prompts deliberately do not defend against (a hostile process that can already
  write to this account's checkout: local Git hooks, the ignored `.venv`) is a recorded non-goal in
  `docs/known-limitations.md`, not a missing check; do not add hook or `.venv` verification to them
  without widening the threat model there first. `doctor` deliberately does not preflight the install-only
  prerequisites (the log directory, the launchd capture files, the property-list directory): install
  validates them before it stops the running agent and says which one refused; `doctor` covers what a
  running agent depends on and what an install leaves behind (record in `docs/known-limitations.md`).
  `agent.parse_service_state` judges each value whole and never cuts it first (a text field over
  `MAX_SERVICE_FIELD_LENGTH` is None; a number over `MAX_NUMBER_DIGITS` digits is None, which also keeps
  `int` from raising); a process id must be positive, and a `pid` line that is not one makes the status
  `UNKNOWN` (`ServiceState.pid_unreadable`), never `STOPPED`, because launchd did name a process.
  An answer that does not come from the agent is a `FAIL` even when it is healthy. The one thing doctor
  ever binds is a loopback port, briefly, to suggest a free one (`doctor.suggest_port`), and only when a
  conflict is found. The remedy says to change `USAGEDASH_PORT` when this shell sets it to a non-empty
  value, because it outranks the config file. Output shows
  the home folder as `~` (`doctor.abbreviate_home`) because users paste it into issues. Logs are read
  without following a link, without blocking, only as a regular file this account owns
  (`doctor.tail_lines`), and control characters are replaced before printing. A new check goes in
  `doctor.diagnose`, and its remedy must be a command the user can run. Do not suggest a remedy that
  this package's own checks would refuse (naming a CLI under `[binaries]` does not make an unsafe
  directory safe).
- **launchd state is parsed from `launchctl print`, which is not a documented interface**
  (`agent.parse_service_state`). Only fields indented by exactly one tab count, because the nested
  coalition blocks carry a `state` of their own. A field not stated or not understood is `None`, and
  `ServiceState.last_run_failed` is true only for a nonzero numeric exit or a signal. `agent status`
  asks launchd once (`agent.service_state`): a second question (loaded, then its state) leaves a gap in
  which a stopping service reads as loaded and not running. "Loaded" is never printed as "running"
  without a pid, and a service that is not loaded stays one line.
- **`agent uninstall` waits out `bootout`, then deletes the plist** (`agent.uninstall`). A stop that
  does not finish deletes nothing. `AgentStillLoadedError` means launchd still lists the service
  after the unload deadline, so it is left running. A failed stop whose outcome is unknown uses the
  same reconciliation as an interrupt: inspect the loaded state and restart only a trusted plist. A plist that cannot then be deleted is started again only from the
  owner-only copy read first (`agent._plist_safe_to_start`, then `agent._start_again`). A copy another
  account could have changed, or a restore that cannot be written, stays stopped. An interrupt uses
  that same choice (`agent._restore_interrupted_uninstall`). A missing plist is not proof launchd has
  dropped the service. `agent._path_exists` uses `lstat`: missing is absent, a dangling link is
  present, and any other failure is an `AgentError`. `Path.exists` is not that check. The interrupt
  still exits 130. `agent status` and `agent uninstall` do not read settings first
  (`cli._manage_installed_agent`). Uninstall names the data directory from the property list it
  removed, read under its lock (`agent.uninstall` returns that environment), never from the settings.
- **One command at a time changes the agent** (`agent._one_change_at_a_time`): install, uninstall, and
  the restart after a login hold an owner-only lock file beside the plist from before they look at
  what is installed until after anything has been put back. Without it a failed install undid a
  concurrent install or uninstall. A new command that changes the installation must take it too.
- **The property list is written as an owner-only file, whatever the umask** (`agent._write_plist`,
  through `open_private_file`), and so is one put back. launchd refuses mode 666 (exit 5 on macOS
  27.0.1) and accepts 664, 644, and 600. A missing `~/Library/LaunchAgents` is created by
  `ensure_private_directory` (`agent._prepare_plist_directory`), after the ancestor walk
  (`private.ensure_no_ancestor_lets_another_account_replace`). A level that already exists is never
  changed, and is refused when another account can change it (`private.ensure_only_owner_can_change`;
  `everyone deny delete` passes).
- **Validate every vendor process at launch**, including direct `collect` and manual `serve`:
  `executables.checked_command` resolves bare and relative commands against the child's actual PATH
  and working directory, applies `executables.canonical_executable`, then passes the canonical target
  to process creation. A recorded path that is no longer on disk is looked up by its file name on
  that checked PATH. When that name is absent, a quota read or `usagedash login` looks up the vendor
  command (`claude`, `codex`, `grok`, or `agy`: `Provider.command_name`) on the same PATH: Claude's
  version file and Grok's download are named for the release, not the command. The file name still wins when it is present. A
  replacement is accepted only when the same canonical check passes. The replacement warning
  is recorded only after that acceptance (`executables._note_accepted_pin_replacement`). The recorded path wins
  while any entry is there, including a dangling link. An omitted child-PATH directory is logged
  once per process (`executables._leave_out_of_child_path`). `rpc.JsonLineProcess` applies it for each collection child and reports unsafe
  executables as `ProviderRequestError`, preserving source isolation. `standing.run_login` applies it
  after the locked settings reload, so a changed binary override cannot bypass the check. Missing bare
  commands fail before spawning. The shared check inspects ownership, ancestry, mode bits, and ACLs
  without opening binaries; agent pinning uses the same check. `executables.checked_link_target` checks
  the original selection ancestry and every link owner before resolving, including aliases to trusted
  dispatchers such as env. Agent helpers share that validator. Relative and empty PATH components
  are interpreted from the child working directory, and an absent PATH uses the system default.
  Resolve each original entry directly; reserializing expanded directories into PATH would turn
  literal colons in a working-directory name into unintended search locations.
- **Check every vendor child's PATH**, including shebang interpreters and commands launched by a trusted
  CLI. `executables.execution_environment` resolves original entries from the actual child cwd,
  canonicalizes and inspects directories, regular files, and retained links, and omits unsafe or
  colon-containing entries with reasons. An empty result uses the non-directory `/dev/null`, since an
  empty PATH string would implicitly search cwd. Filter before resolving a bare vendor name, and use
  that same environment for lookup and process creation: a rejected directory must neither supply
  the CLI nor prevent selection of a safe alternate. `rpc.JsonLineProcess` checks immediately before each
  spawn; `standing.run_login` checks the same way and prepares required macOS helpers under the dashboard
  data directory. Wiring passes the dashboard data directory to each CLI source; RPC prepares helpers
  only when that source actually launches a child, using the resolved source home as cwd. Preparation
  errors become per-source failures, leaving other sources and serve available; logged-out direct Grok
  does not prepare helpers at all. Helper files never go into vendor homes. Shared
  `executables.with_required_helpers` validates each required executable and the complete fallback
  directory; agent installation delegates to it too. Real-process tests cover unsafe node directories
  and link targets, trusted alternates, no safe interpreter, and helper fallback in both launch modes.
- **The installed property list is trusted input, so it is read only if no other account can have
  changed it** (`agent._installed_plist` through `private.read_file_only_owner_can_change`): a failed
  install puts it back and starts it, so a link to elsewhere or a file another account can write
  could run any program as its owner. It is opened without following a link, checked, and read
  through one descriptor, before anything is changed.
- **The log directory's ancestors are checked, not only the directory** (`agent.prepare_log_directory`,
  used by `agent install` and `serve`): an account that can change any directory above the log
  directory, including one above the home, could move the private log directory aside and put its own
  in its place. The same full ancestry walk runs before the directory is created. A level that exists
  is refused like the plist's and never changed.
- **The agent runs `python -P -m usagedash serve`.** Before any installation write or launchd call,
  `agent._checked_python_executable` checks the interpreter's retained spelling, link hops, final
  target, and ancestry, and requires an executable regular target. Executable validation alone permits trusted user-owned directory links
  (`private.ensure_no_ancestor_lets_another_account_replace`, `follow_owned_links=True`), checking
  their target and container ancestry; private-data paths keep the strict default. This supports
  Homebrew Python's directory aliases. Keep the virtual-environment spelling: resolving it to the base interpreter
  changes Python's environment selection. Its working directory is the data directory, and
  with `-m` Python looks there first: a `usagedash.py` left in it while others could write to it would
  be run in place of the dashboard. `-P` keeps the working directory off the import path.
- **A property list is only used if it reads back as what was written** (`agent._as_property_list`).
  `plistlib` writes U+FFFE and U+FFFF, which no XML parser accepts, and a carriage return, which every
  parser reads back as a line feed, so a successful write proves nothing about what launchd will read.
- **Nothing in the log directory is opened through a symbolic link.** The server's log is a
  `cli.PrivateRotatingFileHandler`, which opens it with `open_private_file` at start and after every
  rotation; `agent install` does the same for the two files launchd opens itself. Making the directory
  owner-only does not remove a link put there earlier. Two processes can share the log: each record
  reopens after another process's rotation. `usagedash.log.lock` stays held from the inode check
  through the flush, with a depth counter for nested rollover calls, so a second process cannot
  rotate between the check and the write. Closing the handler holds its thread lock across both
  stream and rotation-descriptor cleanup, including errors, so a concurrent record cannot acquire
  a descriptor about to close.
- **`serve` runs `uvicorn.Server` itself, not `uvicorn.run`**, which swallows the interrupt Uvicorn
  raises again after a clean shutdown on Ctrl-C. A server that cannot start exits by itself
  (`SystemExit`) after logging why.
- **FastAPI's native telemetry is off, every switch** (`api.TELEMETRY_OFF`). FastAPI records
  requests through whatever OpenTelemetry providers the process has. Since 0.165 it adds exporters
  from inherited `OTEL_*` variables only when `FASTAPI_OTEL_AUTO_CONFIGURE` is true, and an explicit
  `auto_configure: False` overrides that variable. The recording switches stay on unless named here.
  `tests/test_api.py` fails if a later FastAPI adds a switch the constant does not name.
- **Loopback only, with signed and sealed exchanges for the page.** Every `/api` route needs proof of the
  owner-only `access-token`, and the page never sends the token: it asks `GET /challenge` for a
  single-use value this process issued, adds a nonce of its own, and signs method, path and query,
  body digest, challenge, and nonce with the token
  (`Authorization: Usagedash <challenge>.<nonce>.<digest>`, `access.RequestVerifier`). The answer is
  signed in turn over the challenge, the nonce, the status, and the body (`X-Usagedash-Response`,
  `api.seal_answer`), and `static/access.js` uses an answer only when that signature is the
  dashboard's own: the server's challenge keeps requests fresh, the page's nonce keeps answers fresh,
  so a recorded answer fits no later request. Nothing in this reads the wall clock. The signatures say
  who sent and who answered;
  every body is sealed as well (`access.BodySealer`: AES-256-GCM under a key both sides derive from
  the token with HKDF-SHA256, `access.seal_key`). The page seals a request body for its method, target,
  challenge, and nonce before it signs the sealed bytes. After token and origin checks accept a signed
  request, the dashboard seals and signs its answer for the challenge, nonce, and status, including
  route errors. Refusals before that acceptance are neither sealed nor signed. The guard hands the
  route the opened JSON (`api.with_body`), and refuses (400) a signed request with a nonempty body
  that is in clear or does not open for it
  (`api.open_signed_body`). A process holding the port, answering the page itself or relaying the
  exchange, sees sealed bytes. `Authorization: Bearer <token>` is accepted, with plain bodies,
  for clients that are not a page (the tests). The page shell and static files served over HTTP hold
  no account data and are public. State-changing routes also require the custom header and either the
  page's own `Origin` or `Origin: null` with a signature (the file page). The cross-origin layer allows
  the `null` origin only and records every preflight it turns away (`api.RecordedCorsGuard`).
- **Both checks run in the `/api` router's route class** (`api.guarded_route_class`), not as
  dependencies: FastAPI decodes a JSON body before it runs a dependency, so a malformed body was
  answered 422 with no token and from any origin. The route class reads the body itself, bounded
  (`api.read_signed_body`), checks first, and hands the route the opened bytes for a sealed body
  or the original bytes otherwise (`api.open_signed_body`, `api.with_body`), so a new `/api` route
  needs the proof, and one that changes something (any method outside `api.SAFE_METHODS`) needs the
  page, by construction. Do not move the checks back into `Depends`.
- **The page never sends the token on the wire or puts it in a cookie, argument, or request URL.**
  `usagedash open` writes `open-dashboard.html`, which is the dashboard page itself
  (`access.write_bootstrap_page`): the served shell with the stylesheet and the modules inlined as
  `data:` URLs, the token and the origin as JSON-encoded globals, and a hash-pinned CSP. A browser
  refuses a module loaded from `file:`, and a module served by the listener would be the listener's
  code. The page addresses `127.0.0.1` only, never `localhost`, which may resolve to `::1`. An
  installed agent is the address (`agent.installed_environment`, then `cli._settings_for_open`): this
  shell's port and settings are not. A plist that cannot be read, or settings that are not valid,
  opens nothing and does not restart the agent. The page is written only when `GET /healthz` answers
  at that address (`cli._dashboard_is_listening`), so a stopped agent is reported instead of opened;
  that probe is a liveness check, not what protects the token. The served page removes the
  `localStorage` item an earlier version of the page kept.
- **The token file is created by linking a fully written temporary file into place** (`access.py`), so
  the server and `usagedash open` starting together always end up with the same token.
- **"Current windows" is decided by a per-account reading sequence, not by timestamps.**
  `accounts.reading_seq` and `quota_snapshots.confirmed_seq` make "the windows of the latest reading"
  exact even for two readings in one second.
- **A quota step's two times are whole microseconds since the epoch** (`observed_us`, `confirmed_us`);
  every other stored time is ISO text to the second, except a recorded login boundary, which keeps
  the fraction of its original instant (`recorded_login_boundaries`). History and retention compare
  the times of one step with a cutoff that can fall anywhere inside a second, and two steps observed
  in that second must still be one before it and one after.
- **Who is logged in comes from the reading, or is asked of the source after a read that gave none.**
  It is never asked before the read: a read can discover a logout or a different login (CLI-mode Codex
  only learns identity from its reads), and an identity taken before it would record the earlier
  account as current.
- **A login is dated from when it was seen** (`collector._read_and_identify`, `seen_at`): the clock
  after the read and the identity lookup returned, not the attempt's start, which dates only the
  reading and the attempt's status. A read can take most of a minute, and an interval dated from its
  start would take what the earlier account used meanwhile. The timeline is stored to the second, so
  a new interval starts at the first whole second at or after that moment
  (`timeutil.whole_second_not_before` in `db.observe_active_account`), never before it.
- **The current login interval is the one recorded last** (`db._current_interval`), not the one with
  the latest time, and no time in the timeline goes back: a new interval starts no earlier than the
  previous one was last observed, and a last observation only moves forward. Ordered by time, a clock
  that stepped back left an earlier login current after a later one was seen.
- **A login that cannot be told is recorded as nobody's** (`collector._who_is_logged_in`). If asking
  the source fails, an interval that belongs to no account is recorded before the token scan runs.
  Leaving the earlier interval open credits that account with usage the scan then moves past for good.
- **The login is committed in its own transaction, before the reading** (`collector._record_login`).
  A login that cannot be stored as it is, is stored as nobody's. If that also fails, the scan is held
  back (`TokenScanError`) and the gap is later recorded as nobody's (`_login_unrecorded_since`). The
  original instant is stored in that same transaction (`db.acknowledge_recorded_login_boundary`).
- **`usagedash collect` exits nonzero when the dashboard would list a source as a warning or an error**
  (`cli.FAILED_SOURCE_SEVERITIES`), judged from its own cycle's report via `api.severity_of`. Do not
  read the stored statuses back. Logged out, and nothing to report yet, exit 0. The account line is
  the label from `collector._read_and_identify`. "not logged in" is only a source that recorded nobody.
- **A limit Codex reports as reached becomes a full blocking window** (`reported_limit`, no reset time)
  when no listed window is already full, so the account reads as out of quota instead of available.
- **An extra Codex limit is keyed by its meter id, never by its display name**
  (`codex.extra_limit_prefixes`, both sources). The id is `metered_feature` or `limitId`. Both sources
  must produce the same key, because one account can be read both ways in one cycle.
- **An extra Codex limit that cannot be read is left out and counted on the card**
  (`codex.unreadable_limits_fact`), in both sources. A limit with no window is counted the same way.
  The main limit's windows are required first (`codex.require_main_limit`).
- **Payload models use strict types with explicit conversions.** `validation.LenientModel` rejects
  implicit text-to-number and boolean-to-number coercion; an integer is valid for a float field.
  `Instant` reads timestamp text, `DecimalAmount` accepts decimal text, and `OptionalIdentifier`
  normalizes blank text to `None`. Infinity and NaN are refused.
  Percentages use `UsedPercent` and epoch times `EpochSeconds`. `schema_boundary` translates parsing
  failures to `ProviderSchemaError` for callers that use it. Codex identity maps `ValidationError`
  directly to `ProviderSchemaError`; Grok session-file validation reaches `scanners.base.isolated`
  and becomes a failed-file `ScanReport`. Preserve those distinct error boundaries.
- **Errors never carry credential material, and neither do their causes.** Validation errors omit
  their input. A decoding error, a non-JSON body, and a transport failure are raised `from None`.
  Proxy and certificate settings the client cannot use are a `ConfigError` by type, with no cause
  (`http.build_client`).
- **Every token total comes from one query** (`db.token_usage`), filtered once in `tokens.py`, so the
  chart series, per-model totals, and per-provider totals cannot disagree.
- **Retail API cost is the published short-prompt standard rate** (`pricing.py`, the listed table or
  a fetched rate), attached in `api._token_report_json` and not inside `build_token_report`. Costs
  are integer microdollars, rounded half up once per model row; an account total is the sum of
  those rows. The page then shows
  each figure to the nearest dollar, and the all-accounts row adds those rounded figures. A used
  component with no published rate leaves the whole model out of the dollar total. Reasoning is part
  of output and is not priced again. The assumptions are in `docs/known-limitations.md`.
  Antigravity ids on the Gemini account are priced by `pricing._priced_as`: the longest
  published Gemini or Claude id the stored name starts with at a hyphen
  (`pricing._longest_priced_prefix`). An exact rate for the full stored id wins, listed or
  fetched. A leftover segment of `lite`, `fast`, `build`, or `preview`, or a segment that
  contains a digit, stays unpriced, so a different product or a longer model number is not
  given the shorter rate. A Claude id stored on the Gemini account, including dots
  (`claude-opus-5.5`), uses Claude's rate the same way. Dots become hyphens, then a dated
  snapshot is resolved before the prefix search. An exact rate for the stored id wins,
  including a rate for the dated id when one effort word follows it. Otherwise
  `claude-haiku-4-5-20251001-low` uses `claude-haiku-4-5`. A date after another
  word, such as `claude-opus-5-5-tiered-20261001`, stays unpriced. A Codex, Grok, or Claude
  account row
  does not use this prefix. `unknown` stays unpriced. Do not strip these suffixes in
  `scanners.gemini.normalize_model` or bump the Gemini parser version: already-stored rows keep the
  name Antigravity wrote, the same way `grok-4.7-build` keeps its name.
- **A fetched rate replaces the listed one for its model; nothing fetches on a schedule.** The page's
  Check rates button (`POST /api/rates/update`) and `usagedash rates update` run
  `rate_updates.update_rates`: one Firecrawl scrape per vendor pricing page, as markdown, with
  `maxAge: 0`. Rates are stored per provider and model (`fetched_rates`), and
  `pricing.rate_in_use` prefers a stored rate to the listed table. A model a page stops listing
  keeps its rate. `usagedash rates reset` clears them. One rate per model prices every hour shown;
  there is no rate history. These are the only requests to a host that is not a vendor's own, four
  for each check, and each holds a public URL and the Firecrawl key, nothing about an account. A
  page that cannot be fetched
  or read is reported in its own outcome and leaves that vendor's stored rates as they were; the
  other pages are still stored.
- **A pricing page is read by its table headings, in code, and refused whole when they are not
  there** (`rate_pages.py`). The Claude and xAI readers each find one table by its exact heading
  row. The OpenAI reader takes every table under the label `Standard`, and each must be a known
  one, told by its heading row, the first row that is not the `Prompt caching` group row
  (`_openai_header`). A model table must hold `Model`, `Input`, and `Output`, may hold the other
  headings in `_OPENAI_KNOWN`, and may hold nothing else and no name twice, so a renamed cache
  heading refuses the page instead of storing no cache price. The images and fine-tuning tables are
  passed over by their whole heading sets (`_OPENAI_OTHER_PRODUCT_TABLES`). Any other table under
  that label refuses the page. Do not go back to choosing which tables to check by the headings
  being checked (a `Model` column, or `Input` and `Output`): a table with two of them renamed then
  passed as some other table, unread. Under another tier's label (`_OPENAI_OTHER_TIERS`: Batch,
  Flex, Fast, Ultrafast) a model table is passed over. The same is true of the two captions in
  `_OPENAI_OTHER_RATE_CAPTIONS` (the GPT-6.2 temporary Ultrafast sentence, and `GPT-6.2 list rates`,
  seen 2026-11-26). Under any other label a model table refuses the page. A later model in one
  category omits the category cell; `_openai_model_row` reads that row only when the table's first
  column is `Category` and the row then starts with the model id. The xAI heading row names
  its three columns twice, so the group row above it is required too (`_XAI_GROUPS`). Firecrawl's
  model-based JSON extraction was tried on 2026-11-10 and withdrawn: it returned a price as a sentence, `null`
  where the page stated a price, and one xAI model of eight. Do not bring it back to survive a
  layout change; fix the reader and add the page's new shape to `tests/test_rates.py`. For these three vendors, a price cell
  must start with a dollar amount that does not run on into a digit, a point, or a comma, so
  `$5.0000001` and `$1,000` are refused, not shortened. It states one amount and no second one: a
  cell with a second dollar sign is refused, never read as its first amount (`_price`). Below a
  table's heading row nothing is skipped by its shape: a row needs one cell per column and exactly
  one model name (`_one_claude_model`; one link for xAI), except an OpenAI category continuation,
  which is one cell short and starts with the model id. A table line needs
  both outer delimiters (`_require_width`, `_is_broken_table_line`). The two rows passed over are named by
  their text (`_CLAUDE_SECTION_LABELS`, `_CLAUDE_LONG_PROMPT`). A new kind of row a vendor adds is
  added there by name; do not go back to skipping by cell count, which reported a page as read while
  a model kept its old rate. Rows above the heading row (the page's own group headings, xAI's excepted) are not
  read, and a row made only of dashes is a delimiter. A run of table lines must open with a heading
  row and then a delimiter row (`_rows_of`), so a table cut in two by a blank line refuses the page
  instead of ending there. A model a page omits altogether keeps its rate;
  `docs/known-limitations.md` ("Fetched rates") records why that is accepted.
- **Gemini has a date-aware standard text rate reader** (`read_gemini_rates`). Discover model IDs
  from their section links, select the standard paid token table, and resolve explicit modality,
  short-prompt, and promotion-date qualifiers. Never take the first amount of a sentence. Specialized
  media, embedding, robotics, and Decisions API sections are excluded by model id
  (`_GEMINI_SPECIALIZED`, including `decision`). Hourly cache storage is excluded. A general-purpose
  section whose text-token feature names changed still refuses the whole page; do not widen the
  accepted input, output, or cache feature names to let that section through. The updater passes its
  UTC check date; unsupported or ambiguous clauses refuse the page and preserve the vendor's stored
  rates.
- **The Rate column names the rate, not whether the row was priced** (`pricing.ModelCost.rate_source`).
  A model whose rate has a blank cell for a component it used is unpriced and still says Listed or
  Fetched. Only a model with no rate at all has none.
- **The cost note dates the newest fetched rate, and does not say every rate is that recent**
  (`pricing.cost_note`). A check that fails for one page, or a page that drops a model, leaves
  older rates in use. The day is the one in the viewer's time zone, the zone the report is bucketed
  in (`rate_updates.fetched_rate_table`).
- **The Firecrawl key is a login-keychain item, written by `security` itself**
  (`rate_updates.store_key_interactively`, service `usagedash-firecrawl`, account from the user
  database). `-w` as the last argument makes `security` prompt, so the key is never an argument, in
  the environment, in the config file, or in the database. Without a key the update is a
  `CredentialUnavailableError` naming `usagedash rates set-key`, which the API answers as 409.
- **One rate update at a time per process** (`api.create_app`, a non-blocking lock around the
  route): a second request while one runs is answered 409 and spends no credits. The route is a
  plain function, so the minutes it can wait on the network are spent on a worker thread.
- **The limit on token counts belongs to the store, not to `TokenCounts`.** One stored row holds at
  most `MAX_TOKEN_COUNT` per count (a `CHECK` in the schema, and checked before a value reaches
  SQLite). `db.token_usage` adds rows up in Python because SQLite's `SUM` fails past 64 bits, and
  `TokenCounts` has no upper limit, so whatever was committed can always be read and added. Scanners
  bound each record at `MAX_TOKENS_PER_RECORD`.
- **One session file never stops the files after it** (`scanners.base.isolated`): unreadable,
  uninterpretable, or unstorable, it is counted as failed by error type, its transaction is rolled
  back, and its cursor does not move.
- **An unexpected exception's message goes nowhere.** The store and the page get the type only
  (`collector._reportable`); the log gets the stack and the types in the chain
  (`collector.describe_without_messages`). Never use `logger.exception` or `exc_info`. The API answers
  with its own plain 500. A handler that fails says so by type only (`cli.MessageFreeHandlerErrors`).
  A SQLite failure after setup is one line naming the type (`cli.main`). A command error or an
  interrupt is one line (`cli._one_line` collapses only `\r` and `\n`). Uvicorn gets `log_config=None`.
  A new handler must derive from that class.
- **The HTTP boundary contains ordinary exceptions and strips chains from cancellations and stops**
  (`api.SealedResponses`, the outermost ASGI layer, not a `@app.middleware` function). It logs ordinary
  failures by type and location, then sends a plain 500 only if the response has not started. That
  answer is sent after the `except` block has ended. A `BaseException` that still leaves the HTTP
  boundary has its `__context__` and `__cause__` cleared first; non-HTTP scopes are delegated unchanged.
- **A log line names a request by its route template** (`api.route_template`), never by its path,
  which holds the account id. A refused request (no valid token, not from the page) is logged at
  warning level the same way (`api._log_refusal`), and an accepted one at info level by its credential
  kind (`api._log_acceptance`), so a copied credential leaves a trail. The server's access log stays off
  (`cli._serve`).
- **Validation errors do not echo rejected input.** FastAPI's default validation answer quotes the rejected
  value, so `api._refuse_invalid_request` answers with the part of the request and pydantic's name
  for the kind of failure.
- **Time helpers refuse naive datetimes**, which Python would convert using this machine's time zone.
- **Owner-only is the permission bits and the macOS access-control list, set every time** and not only
  at creation (`private.py`): the data directory, standing homes, the log directory, the database, the
  lock, the config file, and the token. An inherited "allow" entry makes a `0700` directory readable
  by whoever it names, so the list is removed through the open descriptor (`restrict_to_owner`). A
  symbolic link is refused where one of these is expected.
- **The login timeline has logged-out intervals** (`db.observe_active_account` with `None`), so usage
  after a logout is unattributed and a re-login starts a new interval.
- **Grok usage is never read from its log.** A record does not say whose it is. Do not bring back a
  log parser, a freshness rule, or a bound taken from the login timeline. The plan is the `plan`
  field of `grok usage --json` (`grok_cli._UsageReport`). A missing or unusable plan leaves the plan
  unknown and does not fail the reading.
- **A Grok billing answer without `creditUsagePercent` is 0% used, if it states a complete current
  period** (`grok.CreditsConfig`). The answer is proto3 JSON, which omits a number that is zero; seen
  live 2026-10-03 on an account two days into its week. The reading carries
  `grok.UNSTATED_USAGE_FACT`, so the card shows the 0% was not a stated value. Without a complete
  period it is a `ProviderSchemaError`. Do not make the field required again: the account with the
  most room is the one that leaves it out. The live read is `grok usage --json`, which states
  `usedPercent`, including at zero. A plan window that leaves it out is a schema error, not zero.
- **A Grok login that does not say when its credential was created is not read**
  (`grok.credential_key` raises `ProviderSchemaError`). Two undated credentials of one account have
  the same key, so a switch away and back during a read would pass as no change.
- **A Claude response is counted once, at the largest value of each count, under its earliest line**
  (`db.add_message_usage`, the only writer). It is stored under `db.CLAUDE_USAGE_FILE_KEY` and cannot
  be added, cleared, or replaced by file. A key lives in the same hour and both expire after
  `db.USAGE_RETENTION` (400 days). Before a call changes anything, every row it touches must hold the
  sum of all keys stored in it (`db._verify_claude_usage`). An expired response's key is kept
  (`claude_expired_messages`); the one residual is in `docs/known-limitations.md`. A test seeds Claude
  usage only through `add_message_usage`.
- **A quota step holds until the next one of its account window is observed**, not until it was last
  confirmed. So a snapshot history starts with the step in effect at its start (`db.snapshot_history`),
  `db.prune` keeps the step in effect at the retention cutoff, and the page's sparkline starts at that
  level (`static/format.js` `stepsInEffectFrom`).
- **A source that reads identity and usage separately reads the login again afterwards**
  (`providers.base.ensure_same_login`). A login that changed in between is no data for that cycle.
  The reads are compared whole. Direct Grok compares `grok.credential_key` of the xAI login and, when
  a Cursor hub session was present, of that session too. The Grok CLI source compares
  `grok.login_identity`, because its own run refreshes the token, and, when a hub session is
  present, the account `grok whoami` names before and after the usage read. The CLI source also
  requires the hub to be present, or absent, at both moments: a lookup that fails is not absence.
  Two members of one
  Claude organization are two logins.
- **A window is rolled forward to empty only by a reset later than its reading**
  (`projection._reset_still_ahead_of`). A reset time earlier than the reading that reports it cleared
  none of the measured usage, so the window keeps its usage and has no known reset time. Pace follows
  the same rule: such a reset bounds nothing, and a snapshot last confirmed before it is not a
  baseline (`projection._current_period`). A reading is live only when its age is between zero and
  the staleness allowance; one dated after now is not.
- **A typed error's message holds no text a provider, a CLI, or a session file supplied.** It is stored
  and shown as it is (`collector._reportable`). A CLI's rejection is reported by its numeric code, a
  schema error by declared field names with any other location part masked
  (`validation.summarize_validation_error`), and a schema error is raised with no cause.
- **A Codex rollout is counted once per home, from the largest file of its name**
  (`scanners.codex._plan`). Position and usage are per home and file name. The largest copy is read,
  onward when it is the copy read before and afresh otherwise. A replacement is kept only when its
  read reaches `_replacement_floor` (what was read, or what a cut-short copy still holds). The saved
  position is the end of what was read, not the saved size. While a directory cannot be listed, a
  rollout whose read copy is missing fails that cycle (`CopyOutOfViewError`) and keeps its state.
- **A saved scan position is resumed only in the file it was taken in**
  (`scanners.base.OpenSessionFile.resume`). Claude and Codex cursors carry a digest of the 4 KB
  before the position (`anchor_of`); a file that no longer holds those bytes there was rewritten in
  place and is read afresh, however long it is now. A position outside the file is put right at
  once (`needs_scan`). The whole prefix is not hashed: rollouts reach hundreds of megabytes, so a
  rewrite between scans that leaves those 4 KB alone is missed.
  Gemini opts into full-prefix verification: its cursor also stores a SHA-256 digest of all
  consumed bytes. On a changed file, it hashes that prefix in bounded chunks before resuming,
  then verifies the complete consumed prefix after reading. Prefix-only rewrites replace prior
  usage even if the 4 KB tail is unchanged. This adds reads proportional to transcript size;
  unchanged files still skip scanning. Older Gemini cursors without the digest are reread once.
- **One scan of a session file goes through one open file** (`scanners.base.OpenSessionFile`): the
  saved position, the lines, and the cursor. Do not open the path a second time. A rewrite in place
  is caught by reading those bytes again (`pread`) and fails as `SessionFileChangedError`. Whether
  to open a file is decided from its path's size and time.
- **Two configured Codex homes share no scan state.** One position per file name shared across homes,
  with arbitration between their copies, was tried and produced a new ordering or timing defect in
  every review round. Do not bring it back; a home copied whole into another is counted in both, as
  `docs/usage.md` says.
- **Session files are found with `scanners.base.session_files`, not `glob`/`rglob`**, which skip a
  directory they cannot list without saying so. An unlistable directory is a failed file.
- **Grok's plan comes from the usage answer's `plan` field** (`grok_cli.usage_windows_and_facts`).
  The log is not read for it. A missing or unusable plan leaves the plan unknown.
- **Refresh spacing is measured from when the last attempt returned** (`api.CollectionLoop`), not from
  the collector's last success, and a cycle counts as in progress from the moment it is handed to its
  worker thread. Shutdown waits for a cycle in flight, however often the waiter is cancelled
  (`api._until_done`).
- **The outcome of a worker or a background task is retrieved by a done callback**, never only by
  whoever awaits it (`CollectionLoop._cycle_returned`, `api._log_loop_end`). An exception nobody
  retrieves is logged by asyncio itself, message included.
- **A refresh is refused once the collection loop has stopped** (`CollectionLoop.has_stopped`):
  `/api/refresh` answers 503 instead of "scheduled", because nothing is left to run the cycle.
- **Every account id leaves the API as decimal text** (`api._text_id`). An id is an SQLite row id, any
  64-bit integer, and a browser holds numbers exactly only up to 2**53. The page treats an id as an
  opaque key. Do not add a response that writes an id as a JSON number.
- **A chart measure adds up what it shows; it never subtracts from the total** (`MEASURES` in
  `static/format.js`). Counts arrive as decimal text (`api._counts_text`) and become exact `bigint`
  values through `static/format.js` `parseTokenReport`; totals above 2**53 retain every integer part.
- **On the page, every load and action owns its failure** (`static/failures.js`), so one succeeding
  never hides another's failure.
- **A rename is one operation at a time** (`static/rename.js`): idle, editing, or saving, and while a
  save is in flight nothing else can start. Do not add a second path that saves a name; every race in
  the earlier code needed two saves under way. The draft lives in that state, not in the input
  element, so `renderProviders` rebuilds the cards on every load, form included.
- **Saved Codex scan state must be exactly what the scanner writes** (`scanners.codex._SavedState`). A
  missing total is unknown, not zero. Refused state, or state that is not JSON, costs that one file a
  fresh read. The same holds for the running totals in a rollout: the four counters every Codex
  version writes are required, and the newer cache-write counter may be left out only while the file
  has counted none. A request's own usage is not a baseline and is read leniently.
- **A Grok usage file must state its `turns`.** A changed file replaces what the session contributed,
  so a document without its history is refused instead of being read as a session with no usage.
- **Grok session usage is read from both trees under the working home** (`scanners.grok._SESSION_TREES`).
  `sessions/<project>/<session>/usage.json` is the CLI layout, two directories down.
  `agent-host/sessions/<session>/usage.json` is the agent-host layout, one directory down, and it is
  where sessions have been written since 2026-12-01. Scan both. On 2026-12-07 the two trees shared no
  session id and no turn, so counting each file once did not double count. A `usage.json` anywhere
  else under the home is not a session file. Standing Grok homes stay unscanned. Do not dedup across
  the trees unless a copied session is observed: two files are two contributions, the same way a
  Codex home copied whole is counted in both.
- **API reads go through `Database.read()`** and never wait for a collection cycle's write lock.
- **The 429 backoff is in memory.** After a restart, or in a manual `usagedash collect`, a backed-off
  source is asked once more. Persisting it was judged not worth a schema column.
- **Only account-wide limits, Claude's model-scoped limits, and Antigravity's Gemini pool (`gemini-*`
  buckets) are `blocking`.** Codex code-review and per-feature pools, and Antigravity's Claude and GPT
  pool, are shown but never mark the account out of quota.
- **Quota snapshots are a step function**: a row per change, `confirmed_at` advanced on an unchanged
  re-read. "Current" windows are those confirmed by the account's most recent reading. A step
  continues only while everything measured is unchanged (percentage, reset, blocking, window
  length); only the label is updated in place.
- **What the store keeps as JSON goes through `db.decode_json` / `db.encode_json`**, which refuse
  `NaN` and `Infinity`: Python's own decoder reads them and its encoder writes them, though neither
  is JSON. Hour and day keys are formatted with a four-digit year, not `strftime("%Y")`, which glibc
  leaves unpadded before the year 1000. A `TokenCounts` count must be an `int`.
- **A token counter stated as `null` is malformed, not zero** (`scanners.base.token_count` takes the
  record and the field, so a field left out, which is zero, cannot look like a stated null).
- **A pace forecast is shown only while it is still to come** (`projection._forecast_still_ahead`):
  a reading stays live for minutes, and fast usage reaches its forecast within them.
- **A vendor CLI's line has a length limit** (`rpc.MAX_LINE_BYTES`, 8 MiB): the buffer of what is
  not yet a line is bounded, and consumed line by line rather than copied on every read.
- **Token usage is stored per session file** so a re-read replaces rather than double counts. Claude
  additionally counts each response once by its response id (`message.id`), because transcripts repeat
  usage on every content block and copy history into resumed sessions. The key is that id alone: a
  line's `uuid` is its own, and `requestId` is optional on a line, so neither may be part of it
  (`scanners.claude.parse_transcript_line`). A line with no response id is malformed.
- **At one instant, a Claude line credited to an account outranks one credited to nobody**
  (`db._CountedMessage.order`). A transcript copied into another home is read with that home's login
  timeline, which may not reach back to the line, and the copy must not take the usage away.
- **Claude and Grok tokens are attributed by login timeline**; their session files do not name the account.
  Gemini transcripts (`scanners/gemini.py`) match each response to the email logged in that home's
  `.gemini/antigravity-cli/log/cli-*.log` (`applyAuthResult`), falling back to the standing home's
  login timeline when no session log is present.
- **Gemini quota is read only from standing logins, through Antigravity's `agy`** (`providers/gemini_cli.py`,
  decided 2026-10-29). There is no default home and no direct mode (`config._gemini_sources`):
  running agy in `~/.gemini` every poll would load the working home's plugins and refresh its session.
  A read is one `agy -p /usage --output-format json` run, with no model call (agy 1.4.10). Its input is
  closed so a signed-out home cannot wait for a pasted code (`JsonLineProcess.close_input`), and the
  run is let exit (`wait_for_exit`) because agy writes its log on exit. The identity is the email of the
  `applyAuthResult` record that run wrote to its own `--log-file`, emptied first. Only `gemini-*`
  buckets block. A bucket without `remaining_fraction` is unreadable, never read as zero. Gemini
  bundles start at `wiring.FIRST_STANDING_POSITION` (1): position 0 is the working login
  (`projection._primary_account_ids`), and Gemini's is never read, so the Gemini chip is No data.
  Its advice says the account in use is unknown, never that nobody is logged in
  (`Provider.working_login_is_read`, passed to `projection.advise`). Each Gemini bundle carries a
  `GeminiTranscriptScanner` for its standing home, and the first Gemini bundle also scans
  `settings.working_home` unless that home is already a configured standing source, so conversations
  in `~/.gemini/antigravity-cli/brain` are counted without
  polling `agy` in the working home. That scan is the bundle's `independent_scanner`: it never uses
  the standing login timeline and still runs when that timeline's recording is held back.
  Before a read, the home, `Library`, `Library/Keychains`, `Library/Preferences`, and the keychain
  must each still be private (`private.what_lets_another_account_access`), and the keychain
  preferences file must be there, a regular file only this account can change, that names this
  home's keychain and no other as default and search list (`home_keychain._preferences_select_only`).
  No directory above the home may let another account replace it, and the keychain may have no
  other hard link (`home_keychain._keychain_is_present`, for sign-in and lookups as well as reads),
  because a home listed by hand was never prepared. A home reads as signed out in two cases only: it
  has no keychain yet, or agy refuses to sign in and the keychain definitely holds no agy item
  (`GeminiCliSource.read_quota`, `home_keychain.holds_item`). "No keychain yet" is decided only
  after the ancestors, the home, `Library` and `Library/Keychains` pass, so a link in the way is an
  error, not a signed-out home. A keychain that `security` cannot unlock is an error.
- **A Gemini standing home has its own keychain** (`home_keychain`). agy stores its login through
  `/usr/bin/security` under one fixed item (`svce=gemini`, `acct=antigravity`), and `security` finds
  keychains through `$HOME`, so the child's `HOME` is the standing home and that home's
  `Library/Keychains/usagedash.keychain-db` is its default and only user keychain. A sign-in with the
  real `HOME` would overwrite the working login's item. The keychain has an empty password, never locks
  itself, and is unlocked before every read and before it is configured again for a new sign-in
  (macOS locks it on restart). Anything but a regular file at its path is refused before any
  `security` call, which would follow a link. Never name it
  `login.keychain-db`: macOS ties that name to the account password and refuses any other unlock.
  Name every keychain to `security` by absolute path, so it acts on exactly the path that was
  checked; a bare name is resolved by `security` itself, under `$HOME/Library/Keychains`. Once the
  home holds its keychain, a level that is missing or not private (`Library/Preferences` included),
  missing or unsafe keychain preferences, or a link at the keychain path, is a `ConfigError` (shown
  as an error), not the signed-out `CredentialUnavailableError`: the keychain may hold a working
  login. A home with no keychain file yet is signed out. Each refusal names its remedy: sign in
  again for a missing level or one others can only read; remove the home first when another account
  could have changed it, which `prepare_home` refuses (`home_keychain._remedy_for`).
  `usagedash login gemini` runs plain `agy` (it has no login command), in the home as its working
  directory, after `prepare_home_keychain`. agy's `cli.log` link is accepted like Claude's
  `debug/latest` (`standing._VENDOR_LOG_LINKS`).
- **Local only for now.** A GCP-hosted view would need this Mac to push readings; not built.

## Gotchas

- `CLAUDE_CONFIG_DIR` must **not** be set when targeting the default `~/.claude`: setting it changes the
  keychain item Claude Code looks up. `ClaudeSourceConfig.is_default_home` guards this.
- A child `claude` must not inherit `CLAUDE*` / `ANTHROPIC_*` variables, or it authenticates as the
  enclosing session or an API key instead of the standing login (`claude_cli.cli_environment`).
- A standing Claude login that reads "Claude Code reported no plan limits for this login" while it
  still has an account file usually means its keychain item is not under `claude.keychain_account()`.
  `security dump-keychain` shows each item's `acct`; signing that home in again with the same `--name`
  files it correctly.
- Signing in again to a Claude home the config already lists keeps that listed spelling
  for the keychain name only (`standing._registered_claude_config_dir`). `CLAUDE_CONFIG_DIR`
  is the prepared home, not a fresh resolution of the listed spelling.
  `CLAUDE_SECURESTORAGE_CONFIG_DIR` is the listed spelling when the two differ
  (`standing.login_environment`). A listed spelling that another account could make
  lead elsewhere, or that passes through a link this account owns, is refused before the vendor CLI
  runs (`private.ensure_no_other_account_can_redirect`: the ancestor walk with the last entry
  examined too). Claude hashes the spelling into the keychain
  item and does not resolve it, so a login stored under another spelling of the same directory
  is a different item. `usagedash login` reads that spelling under `config.toml.lock` and holds
  the lock until registration has decided (`standing.sign_in_and_register`). Separate open
  descriptors serialize callers across both threads and processes.
- launchd gives agents a minimal environment. `agent install` pins each resolved vendor CLI as
  `USAGEDASH_<TOOL>_BINARY` (`cli._pinned_executables`, ahead of the config via `config._binary`),
  the port, the data directory, a config file the environment named, and this shell's `HOME`
  (`cli._install_agent`). A missing CLI is pinned as its own bare name, which `config._binary`
  interprets as PATH-only lookup: later default-directory or config-file discovery cannot bypass the
  install-time PATH checks. Other relative environment values remain invalid. Reinstall to discover
  a later CLI outside that checked PATH. An unnamed config stays unnamed, so a missing default file
  is not required. Reinstall after moving a CLI, including a Homebrew cask upgrade that deletes the
  version directory the pin names. Until that reinstall, a start whose pinned file is gone uses the
  checked-PATH file of the same name, or the vendor command when that name is the release
  (`executables.checked_command`, `fallback_name`). Each pinned CLI is checked and stored as its canonical path
  (`executables.canonical_executable`): the file and its ancestors must be
  owned by this account or root and not writable by another account or through an ACL. A missing
  CLI is allowed only under an existing parent that passes `ensure_only_owner_can_change`.
  The file check uses `what_lets_another_account_change_by_path`, so native binaries need execute
  permission but not read permission.
  The agent's PATH (`agent.agent_search_path`) keeps shell order, then CLI and system directories,
  deduplicated by canonical path. Empty PATH entries, missing directories, paths whose spelling or canonical
  form holds `:`, and directories another account could change are left out. Validation failures,
  including missing, unsafe, or unexaminable directories and canonical paths containing `:`, produce
  warnings with reasons separated by semicolons. Empty entries are skipped silently. A candidate path
  containing `:` before canonicalization is left out and reported like the others ("its path holds the PATH
  separator"): it was silent once, and `doctor` then could not say why a command that CLI starts by name was
  not found. It comes from a pinned CLI at a path with a colon, or from a relative entry resolved from a
  working directory whose name has one.
  `executables.canonical_directory` checks the canonical directory and its
  ancestry, then `executables._refuse_an_executable_entry_another_account_could_change` scans its entries.
  Every regular file and link target must pass the path-based check, including non-executable files:
  ownership or ACL rights such as `writesecurity` and `chown` can enable execution later
  (`private.what_lets_another_account_change_by_path`, `os.lstat` plus `acl_get_link_np`), so a
  root-owned execute-only binary need not be opened. Every retained link hop is checked, not just
  the final resolved file: PATH lookup follows those links again. Each hop must belong to this account
  or root, including a leaf under a root-owned sticky directory whose owner could retarget it.
  A dangling link passes only when
  its existing parent is safe; a missing entry under a sticky directory is not safe to run later.
  System directories get the same checks; an unexaminable or unsafe helper omits the whole directory.
  If that loses the required `security` command, `agent._with_required_helpers` validates
  `/usr/bin/security` through `executables.checked_executable` and exposes a canonical link in a checked
  owner-only `agent-bin` under the data directory. Claude invokes bare `security` for keychain access.
  Unsafe targets, unsafe fallback contents, conflicting links, and PATH separators in the fallback
  directory fail before launchd changes; reinstall reuses a matching safe link.
  Extend `executables.REQUIRED_PATH_HELPERS` when a vendor adds another required system command.
  Only programs get the `administrators_may_write=True` allowance for the `admin` group's write bit
  (`private.ADMINISTRATORS_GROUP_ID`), as on Homebrew's prefix. Administrators can become root;
  other group and other-write bits and ACL write grants still refuse. Private dashboard directories
  retain the strict default. Do not restore an unchecked PATH directory to silence an install warning.
- `launchctl bootout` returns before the old process has exited; `agent.install` and `agent.uninstall`
  wait until launchd no longer lists the service. Install otherwise fails to re-register with
  "Bootstrap failed: 5". Uninstall otherwise deletes the plist while the old process is still listed.
- `launchctl print` exits 113 for a service launchd does not list. Only that means "not loaded"
  (`agent.is_loaded`); any other failure is an `AgentError`, or a reinstall would take a running agent
  for one that was never there.
- The config file is read through `read_file_only_owner_can_change` before executable settings are
  parsed (`config._read_toml`). A file another account can write, or a symbolic link, is refused and
  left unchanged. A file others can only read is made owner-only on that read. `serve`, `collect`,
  `login`, and `agent install` check the config directory's ancestors first. Those commands, plus
  `status`, `rates`, and `open`, also refuse a data directory another account can replace. `open` then requires
  a 200 from `GET /healthz` (`cli._dashboard_is_listening`): nothing on the request, no redirect, no
  proxy, only the status is read. The exchange runs on a daemon thread waited for one deadline, so a
  listener stalled in connection setup, a header, or informational responses means nothing is
  listening; an answer the probe timed after the deadline is ignored, however late this thread reads
  it. Closing the client could not bound connection setup.
  The plist and log directories get the same ancestor check. A command error, an interrupt, a plist
  that cannot be parsed, and a config that cannot be examined are one line (`cli._one_line`,
  `agent._path_exists`, `standing._config_file_is_present`). An interrupt in uninstall recovery still
  exits 130.
- Tests that run `agent install` through `cli.main` must not reach this Mac's launchd or listener:
  `TestCommandLine` stubs `cli._wait_until_answering` for every test, and a test of the wait itself
  passes its own clock and fakes `agent.service_state` and `cli._dashboard_is_listening`
  (`tests/test_diagnostics.py`). Without the stub the wait asks the developer's own running agent, and a
  test passes or fails by whether the dashboard happens to be up.
- On a Mac where `/usr/bin/uux` belongs to another account (seen on macOS 27), `/usr/bin` and `/usr/sbin`
  are left off every agent PATH. That is the unsafe-directory rule working as written, and it is why the
  install warning is long on such Macs. `security` is supplied through `agent-bin`; other `/usr/bin`
  tools are not on the agent's PATH, so a vendor CLI that shells out to one by bare name may not find it
  (not observed to fail; the running agent on that Mac has read quota with that PATH).
- Lenient pydantic models all derive from `validation.LenientModel`; scanner skip rules live in
  `scanners/base.py`. Add to those, do not re-declare them per provider.
- The HTTP client is `httpx2` (the maintained successor Starlette's test client now requires), not `httpx`.
- Tests that spawn a child process see the outer environment; assert on the keys you set, not on the
  whole environment.
- The vendor payload shapes are undocumented. When one changes, the source reports `ProviderSchemaError`
  under "Data sources"; fix the pydantic model in the matching provider module and add a test.
- `SCHEMA_VERSION` is 3. A database stamped at version 1 gains `recorded_login_boundaries`, and one
  at version 2 gains `fetched_rates`, each in the same transaction as its version stamp
  (`Database._migrate`). The version is checked only when a command starts (`Database.initialize`),
  so a running agent keeps serving a database a newer checkout has migrated, on the code it started
  with; a checkout from before a migration refuses the newer database when it starts. Run
  `usagedash agent install` after updating, and try an unmerged branch against a scratch
  `USAGEDASH_DATA_DIR`, never the real one: back on `main`, the agent's next start would refuse the
  database the branch migrated. The next schema change adds another
  migration instead of editing `_SCHEMA_STATEMENTS` for a database that is already stamped. A
  database created by a build from before the initial merge has an older table layout under version
  1; move it aside and let the dashboard create a new one.
- A new payload field must be declared with the type the provider actually sends. The models are
  strict, so `float` accepts a JSON integer but `int` does not accept `300.0`, and a number sent as
  text needs `DecimalAmount`.
- **The package version is `__version__`.** `pyproject.toml`, the Codex client info, `usagedash version`,
  the first line of `usagedash doctor`, and the newest `CHANGELOG.md` heading name that same version.
  A release is the git tag `v` plus that version, created after the change is on `main`. Upgrade steps
  are `docs/upgrading.md`. `tests/test_version.py` locks the four strings together.
- Do not build a path or a launchd label from `USER`, `LOGNAME`, or `HOME`. `agent.agent_paths` takes
  the account name, and the home when none is passed, from the user database (`agent.account_home`).
  A home that is not absolute is an `AgentError`.
- A scanner must validate a record completely before it changes carried-over state
  (`scanners/codex._apply_line`); advancing running totals for a record that is then rejected loses usage.
- The tests' model that the listed table lacks is `claude-fable-6-1`. When a release lists it, pick
  another unlisted name in `tests/test_rates.py`: those tests need a model only a fetch has priced.
- Browser tests are `npm run test:browser` (`tests/browser/demo.js`), with synthetic accounts. The
  Check rates button's request logic is also tested in Node (`tests/js/rate-update.test.js`).
- The page's loads go through `latestOnly` (`static/latest.js`), so an older request answered late can
  never replace what a newer request shows. Use it for any new load that can overlap itself.

## Contributing

Install and everyday use are in `README.md`. How to propose a change is in `CONTRIBUTING.md`.
Accepted behavior is in `docs/known-limitations.md`. Changes land through a pull request.

Page development tools are locked in `package-lock.json`. `npm run format:check` checks the page,
tests, and workflow formatting. `npm run test:browser` runs Playwright on the actual page with the
signed demo API in `tests/browser/demo.js`, including both appearance modes and narrow screens.
`npm run screenshot` generates the README images with synthetic accounts; never substitute live
account data. `AGENTS.md` lists the complete development checks.
