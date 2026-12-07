# Known limitations

Install is in the [README](../README.md). Everyday use is in [Usage](usage.md). How the pieces fit
is in [Architecture](architecture.md). This file records behaviour that is deliberate and
understood, so a later change does not treat it as a defect or revive an approach that was already
tried.

- [A Claude response first seen after part of it has expired](#a-claude-response-first-seen-after-part-of-it-has-expired)
- [A Codex map entry is kept when the main pool names no meter](#a-codex-map-entry-is-kept-when-the-main-pool-names-no-meter)
- [The access token is created once and stays valid](#the-access-token-is-created-once-and-stays-valid)
- [What `agent install` and `usagedash doctor` can and cannot tell you](#what-agent-install-and-usagedash-doctor-can-and-cannot-tell-you)
- [The retail API cost uses the short-prompt standard rate](#the-retail-api-cost-uses-the-short-prompt-standard-rate)
- [Gemini quota is read only from standing logins](#gemini-quota-is-read-only-from-standing-logins)
- [A standing Grok home signed in before the unified CLI](#a-standing-grok-home-signed-in-before-the-unified-cli)

## A Claude response first seen after part of it has expired

A Claude response is counted once, at the largest value of each count, under its earliest line
(`db.add_message_usage`). Once its usage expires (`db.prune`, 400 days), its key is kept in
`claude_expired_messages` and the response is never counted again, whichever of its lines a later
scan reads.

A response the store has never seen, and whose lines fall on both sides of the start of the first
day retention keeps, is counted from whichever of its lines arrive first:

- its line inside retention, read alone, counts it under that line's hour, inside what is kept;
- its earlier line, read with it or later, moves it into the expired hours, and the next prune
  removes it and remembers its key.

So the totals for that one response depend on which of its lines are read, and in what order, until
the earlier one is read. Only a transcript holding usage more than 400 days old that the dashboard
never read before can do this: a session resumed after that long copies its history into a new
transcript. A response's lines are written while it streams, minutes apart, so it straddles the
start of a day only if it was streaming at midnight UTC.

Refusing any response first seen within a day after the first kept day was tried and withdrawn. It
moved the same dependence on read order to the end of that day, and a refused response came back
when a later scan read only its later line.

## A Codex map entry is kept when the main pool names no meter

The meter map is keyed by meter id, and that id is the main pool's `limitId`
(`codex_cli.parse_rate_limits`). When the main pool names one, the map entry with that id is the
same pool and is not shown again.

When the main pool names none, the same windows, reached flag, and display name are not a meter
id. Two meters can both be an unnamed weekly window at the same percentage. Skipping every entry
that matches would drop those meters and record nothing about them. Those entries are kept, so a
copy of the main pool can also appear once more, as a limit that does not block.

Treating a matching snapshot as the main pool was tried and withdrawn. Distinct meters with that
snapshot disappeared.

## The access token is created once and stays valid

`ensure_access_token` creates the token by linking a finished file into place, and every later caller,
the server and `usagedash open` alike, returns that same token. Replacing it on every start would sign
the open browser out on every launchd restart.

The dashboard therefore never has to receive the token. The page is an owner-only local file that
holds the token as a JavaScript value. Before each request it asks the process it is talking to for a
challenge (`GET /challenge`), adds a nonce of its own, and signs method, path and query, body digest,
challenge, and nonce with the token (`Authorization: Usagedash <challenge>.<nonce>.<digest>`,
`access.request_signature`). The server accepts a signature only over a challenge it issued and has not
seen used (`access.RequestVerifier`), and signs its answer, whatever it is, over the challenge, the nonce,
the status, and the body (`X-Usagedash-Response`); the page uses an answer only when that signature is
its own. The server's challenge keeps requests fresh and the page's nonce keeps answers fresh. Every body
is sealed as well (`access.BodySealer`, AES-256-GCM under a key both sides derive from the token) and
bound to the same exchange; a signed request whose body is in clear or does not open is refused
(`api.open_signed_body`). A process that has only just bound the vacated loopback port receives
signatures over challenges of its own, never the token, and sees sealed bytes: it cannot sign, alter,
replay, or read anything. Nothing depends on the wall clock. The page addresses `127.0.0.1` only, never
`localhost`, which a browser may resolve to `::1`.

What remains, and why it is accepted:

- **Each request is two round trips, and a restart between them fails one poll**: the new process does
  not know the challenge; the next poll, 30 seconds later, succeeds.
- **Challenges can be asked for without a token.** At most 256 are held and the oldest is forgotten
  first, so a flood only makes the page's request fail until its next poll; a signature that does not
  match leaves its challenge held.
- **A token an earlier page stored in the loopback origin stays readable there until the dashboard's own
  page runs** (`access.forgetStoredToken`), or until that origin's site data is cleared.
- **A bookmark or history entry saved from the earlier hand-off still holds the token in its fragment.**
  It signs nothing in, but holds the current token until the token file is deleted and recreated.
- **The page's code is copied into the file** (`access.assemble_bootstrap_page`): a browser refuses a
  module loaded from a `file:` URL, and one served by the listener would run with the token in reach. A
  page opened before an update runs the older page until `usagedash open` is run again.

These designs were tried and withdrawn:

- The token in a URL fragment after the listener signed a nonce. A process that had just bound the
  port received it.
- Signing over a page nonce and the wall-clock time. A restart or a clock set back let a captured
  signature replay once.
- Signing without sealing. A port holder read a rename's label, and one relaying a kept connection
  read both directions.
- Freshness from the listener's challenge alone. A recorded answer replayed behind a re-issued
  challenge.
- A tokenless served shell polling unsigned. A port holder could feed it fabricated data.

## What `agent install` and `usagedash doctor` can and cannot tell you

`agent install` exits 0 when `GET /healthz` on the agent's port answers 200 within about 20 seconds. No
probe starts after the deadline, but a step already running is not cut short, so a slow health request
(up to 2 seconds) or a slow `launchctl` call (up to its own 30-second limit) can run past it. That
proves something answered the health check, not that the agent did. An older process still holding the
port, such as a `usagedash serve` started by hand, answers it too. `usagedash doctor` compares the
process holding the port with the agent's pid and reports a failure when they differ, or when the agent is
not running at all and something else answers.

- **An install that does not answer is not rolled back.** The new agent stays installed and launchd
  keeps restarting it. A slow start can still come up, and removing the agent would remove the evidence
  the user needs. The previous agent is not put back either, because it was already stopped.
- **`doctor` can tighten a file's permissions, as every command can.** It reads the config file and the
  agent's property list with the same reader as the rest of the commands
  (`private.read_file_only_owner_can_change`). A file this account owns that other accounts can read is
  made owner-only on that read; a file another account can write is refused and left as it is. So a
  `doctor` run does not preserve a mode of 0644 for diagnosis.
- **A data directory others can open is a warning, not a failure.** `doctor` fails when another account
  can change the data directory, and warns when one can only look at it: any group or other permission
  bit, or any access-control entry, including a deny or the owner's own. The files in it are owner-only
  on their own, so what shows is the folder's listing and the sizes and times of what is in it. It does
  not tighten the folder; `usagedash agent install` does, as every start of the server does. It also fails
  when this account cannot write to the folder, since the database and its journal live there; a folder
  this account cannot even open is reported as one that cannot be examined.
- **`doctor` does not foresee every step `agent install` takes.** `agent install` validates all of these before
  it stops or replaces the running agent: the interpreter, the log directory and its ancestors, the launchd
  capture files (a symbolic link there is refused), the property-list directory and its ancestors, the
  required helper, and the installation lock. When one refuses, the install fails at once with one line that
  names the step and the path, so a failed install has its own diagnosis and a running older agent is left
  as it was.
  `doctor` is for what the install cannot say: an install that succeeded and does not answer, and what a
  running agent depends on while it runs. That is why it checks the data directory (the database's journal
  lives there for as long as the agent runs), the command line tools as the collector resolves them, and
  the helper the collector prepares, and why it does not check the log directory, the capture files, or the
  property-list directory beforehand: a symlinked capture log or an unsafe `~/Library/LaunchAgents` stops the
  next `agent install` and nothing that is already running. A report can therefore end "working" while a
  reinstall would be refused; the refusal is printed by the reinstall, not by `doctor`.
- **`doctor`'s previews of what install and the collector will do are advisory, and where one differs from the
  real step, the real step's message wins.** Two differences are known and accepted:
  - _The helper preview judges the data directory as it is now._ `agent install` makes a data directory this
    account owns private before it prepares the helper, so a directory that is owner-owned and currently
    writable by another account can make the preview name a refusal that install repairs on its way. The same
    directory is already a failure of its own in the report ("Another account can change the data directory"),
    with the same fix, `usagedash agent install`, so the user is sent to the same command either way.
  - _The installed-PATH check names a discarded directory as holding a vendor CLI when the first match by name
    on the recorded PATH is in it._ The collector, having discarded that directory, may run a later copy of the
    same CLI from a safe one, so "the tools it starts by name will not be found" may not apply. The directory is
    still one the collector discards, and the fix it names (make it writable by you alone, then run
    `usagedash agent install`) is correct and does no harm.

  Neither preview is a gate: neither changes whether the dashboard is reported as working.

- **The port holder is only what this account can see.** `doctor` asks `lsof`, which lists only this
  account's processes without administrator rights, and counts only a listener that a connection to
  `127.0.0.1` reaches. A holder it names is real; an absent holder is not proof the port is free, and it
  is never taken for another program. A nonzero exit from `lsof` is no answer at all, even when it printed
  a listener first: it exits 1 for "nothing listens" and for "could not examine everything", and a partial
  list could name a holder that an unseen process shares the port with. With the agent running and no holder visible, a healthy answer is a
  warning that doctor could not tell whether the agent gave it, not an all-clear. The probe of `/healthz`
  is what says whether anything answers.
- **launchd's state comes from `launchctl print`**, which Apple does not document as an interface. A
  field the parser does not find is reported as not stated, and a run is called a failure only for a
  nonzero numeric exit or a signal. A launchd release that renames a field makes `agent status` and the
  early end of the install wait less specific; it does not stop the install from checking `/healthz`.
- **The agent's logs are screened, not proven clean.** `doctor` prints the last lines of the agent's two
  logs when something fails, because users paste the output into issues. The server logs error types and
  route templates, never account ids or credentials, but a crash before logging starts can put a Python
  traceback in `launchd-stderr.log`. Each line is screened first (`doctor.screen_for_sharing`): email
  addresses, a value after `Bearer`, the user and password of a `scheme://user:password@` address, and
  any run of 32 or more token characters are replaced, and after a name that holds `authorization`,
  `secret`, `token`, `cookie`, `credential`, `password` (also `passwd`, `pass word`, `passphrase`), or an
  `api`, `access`, or `private` key (`api_key`, `API-Key`, `API Key`, `apikey`) followed by anything but a
  separator, of any length, so `DB_PASSWORD`, `password[0]`, a quoted name, and a long dotted field name
  all match) and its `=` or `:`, **the rest of the line** is replaced. The same screen
  runs over the whole report, not only the log lines, because the report also echoes settings values and
  paths. Neither the value's syntax nor the name's shape or length is modelled: a screen that parses
  either is bypassed by the next syntax (a scheme and a credential, an escaped quote, a comma inside the
  value, an index on the name, a name past the allowance for one). The cost is the remainder of such a
  line, including a remainder that is only an error type: `password: ValueError` cannot be told from a
  password that is the word `ValueError`, so a reason such as `PermissionError` after
  `/usr/local/bin/1password-mcp:` is replaced too, because that path holds the word `password`. A log
  line longer than the window `doctor` reads (8 KiB) is reported as too long, with the path of the log,
  and not shown, because the cut end of a line may have lost the name that says its value is a credential.
  A line of more than 4096 characters, in a log or in any field of the report, is replaced whole by a note
  of its length and is not read at all, for the same reason and because several of the screen's patterns
  cost the square of a line's length (about two seconds at 48,000 characters before the cap). Two things
  pass: a short credential printed under a name that holds none of those words, and a value
  printed on a later line than its name. Nothing user-facing promises that the output holds no
  credential: the home folder is shown as `~`, and the README and the bug template tell users to read the
  output before posting it.

## What the README prompts do not defend against (non-goals)

The prompts in the README have a coding agent run `git`, `uv sync`, and `.venv/bin/usagedash` in the user's own
checkout. That is code this account already owns and already runs. The project's threat model is another
account on the same Mac, and everything private here is owner-only for that reason; it does not extend to a
process that can already write to this account's files, because that process already runs code as the user and
the prompts give it nothing it lacks.

What the install and update prompts do check is what an outside party could change about **which code** is
used: the checkout's remote is compared silently with the repository's address (never printed, since a remote
can carry a credential), the tree must be clean, no commit may be on the checkout that is not on the
repository's `main`, and the only merge is a fast-forward of `origin/main`. Their exact text is locked by
digest in `tests/test_readme_prompts.py`.

What they do not check, on purpose:

- **Local Git hooks.** `.git/hooks` is not part of the tracked tree, so a clean `git status` says nothing about
  it, and `git merge` runs a `post-merge` hook as the account. A hook there was put there by something that
  could already write to `.git`.
- **The ignored virtual environment.** `.venv` is ignored by Git, `git status` does not list it, and `uv sync`
  does not reinstall a package that is already installed, so a changed `.venv/bin/usagedash` survives the
  checks. Changing it takes write access to the checkout.
- **The repair, account, and removal prompts run the checkout's `usagedash` without the checkout checks.**
  They act on an install the user already runs: the agent they diagnose, sign in to, or remove is that same
  code, started by launchd as the account. They never fetch, pull, or sync anything.

If the threat model were widened to a hostile same-account process, it would also have to cover the shell
profile, `~/.claude`, the keychain, and the launchd property list, which no prompt here can verify. That is a
different project.

## The retail API cost uses the short-prompt standard rate

The token section prices each account's tokens at the vendors' published pay-as-you-go rates
(`pricing.py`, snapshot updated 2026-11-04 with Gemini; other vendor tables read 2026-10-08; Claude
Fable 5.2 and Mythos 5.2 added 2026-11-10; and any rates fetched since, see
[Fetched rates](#fetched-rates)). The figure is what those tokens would have cost on the API.
It is not the subscription charge.

An hourly total does not say which requests were long-context, batch, fast, priority, or served from
a regional endpoint, so those multipliers are not applied. That includes Claude's higher price above
the short prompt, the US inference multiplier on Claude 4.6 and later, OpenAI's data-residency and
FedRAMP percentages, and xAI's US-endpoint and priority multipliers.

Claude stores cache writes as one count. The price uses the published 5-minute write rate (1.25 times
input), not the 1-hour rate (2 times input). Haiku 5.5 is priced by prompt length; the figure uses
the rate at or below 100,000 prompt tokens.

`grok-4.7-build` and `grok-4.6-build` are priced as the public short-context `grok-4.7` and
`grok-4.6` models. `grok-4.7-fast` is a different product and is not priced. xAI publishes no
cache-write rate, so a Grok model that recorded cache writes is left out of the dollar total.

Antigravity stores extra words on a published model id (`gemini-4-hydrogen-tiered-high`,
`gemini-4-carbon-medium`, `claude-opus-5-5-low`). On the Gemini account, a stored id with no
rate of its own is priced as the longest published id, listed or fetched, that it starts with
at a hyphen. An exact rate for the full stored id wins, including a longer fetched id. The
stored name stays as Antigravity wrote it. A leftover segment of `lite`, `fast`, `build`, or
`preview` leaves the row unpriced when that full id has no rate of its own. A leftover segment
that contains a digit does too, so `claude-opus-5-6` is not priced as `claude-opus-5`. An id
that is itself on the price list, such as `gemini-3.5-flash-lite` or `gemini-3.1-pro-preview`,
uses its own rate. The same prefix is not applied to a Codex, Grok, or Claude account row.
`grok-4.7-build` remains the explicit alias for `grok-4.7`.

Antigravity also stores Claude model ids on the Gemini account, sometimes with dots
(`claude-opus-5.5`) and sometimes with extra words (`claude-opus-5-5-tiered-low`). Those rows
use Claude's published short-prompt rate, including Claude's cache-write rate when the row
recorded cache writes. A dated snapshot is resolved before that prefix. An exact rate for
the stored id wins, including a rate for the dated id when one effort word follows it.
Otherwise `claude-haiku-4-5-20251001-low` uses `claude-haiku-4-5`.
A date after another word, such as `claude-opus-5-5-tiered-20261001`, stays unpriced.
A Claude id stored under Codex or Grok is not priced from Claude's table.
A row whose model is `unknown` stays unpriced.

`gpt-5.6-sol` uses the published standard rate. That rate is promotional at least through
21 November 2026.

Gemini models use Google's published standard short-prompt rates (at or below 200,000 prompt tokens).
Google publishes no per-token cache-write rate on the standard pay-as-you-go tier, so a Gemini model
that recorded cache writes is left out of the dollar total.

The Gemini rate snapshot was added on 2026-11-04; Carbon was added on 2026-11-11; Hydrogen was
added on 2026-11-16 ($1.50 input, $0.075 cache read, and $7.50 output per million tokens).
The Carbon and Argon rates in the listed table are promotional through
30 November 2026, and 3.8 Flash through 31 December 2026, per
[Google's pricing page](https://aistudio.google.com/docs/pricing). 3.6 Flash's listed cache-read
rate is the 2026-11-04 figure. A successful check stores the page's current cache-read rate in
its place. The static table does not automatically switch rates on promo dates or apply historical
rates by request date.

The page rounds each shown figure to the nearest dollar. The all-accounts row adds those rounded
figures, so it can differ by a dollar from rounding the exact combined total. Half a dollar rounds
away from zero.

Reasoning tokens are part of output and are not priced a second time. A model with no published rate
for a component that was used stays in the table with its token count and is left out of the dollar
total. No partial price is shown for that model.

This is the comparable API price hourly totals can support. They do not carry the request-level
qualifiers the vendors bill on.

### Fetched rates

**Check rates** and `usagedash rates update` read the Claude, OpenAI, Gemini, and xAI pricing pages through
Firecrawl and store the rates each states (`rate_updates.py`, `rate_pages.py`). A fetched rate
replaces the listed one for its model, and prices a model the listed table lacks. The same
assumptions hold for a fetched rate: short prompt, standard tier, Claude's 5-minute cache write,
OpenAI's 30-minute cache write.

- **A rate applies to every hour shown, not from the day it changed.** The store keeps one rate per
  model. After a vendor changes a price, usage from before the change is priced at the new rate too.
  A per-hour rate history was judged not worth it for a comparison figure.
- **A model a page no longer lists keeps the last rate it had.** Vendors drop older models from the
  page while their tokens are still in the store. `usagedash rates reset` removes every fetched rate.
- **The readers follow each page's observed layout** (2026-11-10; Gemini 2026-11-16). The Claude and xAI readers each
  find one table by its exact heading row. The OpenAI reader takes every table under the label
  `Standard`, and each must be one that label carried on that day: a model table, whose heading row
  holds `Model`, `Input`, and `Output`, may hold `Category`, `Cached input`, `30m write`, and
  `12h write`, and holds nothing else and no name twice; or the images or fine-tuning table, known
  by its whole heading set and not read. Any other table under that label refuses the page, whatever
  was renamed in it. Under `Batch`, `Flex`, `Fast`, or `Ultrafast` a model table is passed over.
  The same is true of two captions seen on 2026-11-26 that sit directly above a model table and
  are not the standard rate: the sentence that introduces GPT-6.2's temporary Ultrafast price,
  and `GPT-6.2 list rates`. Under any other label a model table refuses the page. A later model
  in one category is printed without the category cell; that row is read only when it starts with
  the model id. The xAI heading row names its three columns twice, so the
  group row above it, which says the first three are the short-context prices, is required. A page
  whose layout changed in a way a reader checks is refused whole and reported next to the button;
  its vendor's rates stay as they were. It is not read loosely: Firecrawl's model-based extraction
  was tried first and returned a price as a sentence, a blank where the page stated a price, and one
  model of eight.
- **A damaged table refuses the page; a model the page leaves out is not damage.** For Claude,
  OpenAI, and xAI, each row below a table's heading row must have one cell per column and name exactly
  one model. The exception is an OpenAI row that continues a category: it omits that cell and is read
  when it starts with the model id. A table line must be delimited at both ends, and a price cell must
  state one dollar amount and no second one. Only
  Claude's `Additional models` label and its longer-prompt row directly
  under a model are passed over there. Rows above the heading row, which are the page's own group
  headings, are not read (xAI's group row is the exception), and a row made only of dashes is a
  delimiter. A run of table lines must open with a heading row and then a delimiter row, so a table
  cut in two by a blank line, or by a row that lost both its delimiters, refuses the page instead of
  ending the table there. What a reader cannot tell apart is a page that omits a model by mistake from one where the vendor stopped listing it: both are a row that is not there. That model
  keeps the rate it has, which is the behaviour for a dropped model above. Refusing a page for
  listing fewer models than the last fetch was considered and not done: vendors do remove models,
  and every later check would then be refused.
- **A reader refuses the changes it checks for, and a change that keeps every checked thing is
  read.** Each reader checks the headings, the row and cell shapes, and the labels named above. A
  vendor can change what a page means and keep all of those: give a column a new meaning under its
  old heading (the `5m writes` column holding another duration's price), put a table
  under a label the reader knows for another tier (a standard table under `Batch` is passed over, a
  batch table under `Standard` is read), change an OpenAI table's label and one of its headings at
  once (it is then neither under `Standard` nor recognisable as a model table, and is passed over
  like the audio tables), print a promotional price in a plain cell with the
  promotion explained in a paragraph, or reword a paragraph that qualifies the tables and is not the
  line directly above one. Such a
  page is read, and the amounts it prints are stored. This is accepted for three reasons. The
  alternative is to compare the page with a remembered copy and refuse any difference, which
  refuses every routine edit a vendor makes. The figure is a comparison estimate and not a charge.
  And a rate that moves is not silent: the status line names every model whose rate changed, with
  the rate before and after, and `usagedash rates reset` returns to the listed table.
- **Gemini refreshes use standard paid text-token rates.** The reader selects text modalities and
  prompts at or below 200k tokens, excludes hourly cache storage, and excludes specialized products
  (media, embeddings, robotics, and the Decisions API) by model id. A renamed general-purpose
  text-token feature still refuses the page. Promotional dates are resolved using the UTC check
  date. New general-purpose model IDs are discovered from the page. Ambiguous prices or changed
  table layouts fail the Gemini update and preserve stored rates. On 2026-11-16 the Decisions API
  section was what made a check refuse the whole page; leaving that section in the text-token
  feature check would keep every later Gemini rate at its last successful read. Promotions change
  when another check runs; there is no background rate refresh or historical repricing by request
  date. Models omitted by Google retain their previous rate.
- **OpenAI's page lists only its current models.** An older model, `gpt-5.6-sol` for one, is priced
  from the listed table until the code changes.
- **A Claude model is named from its display name**: `Claude Fable 5.2` becomes `claude-fable-5-2`.
  A model whose id does not follow its name that way is not matched and stays on the listed table.
- **Nothing checks rates on a schedule.** Each check sends four requests, one per page, and spends
  a Firecrawl credit for each. They are the only requests this dashboard sends to a host that is not
  a vendor's own, so a check runs when asked.
- **The note under the heading dates the newest fetched rate only**, by the day in the viewer's time
  zone. A check that fails for one
  page, or a page that drops a model, leaves older rates in use, and the note does not date those.
- **The button's request logic is tested in Node.** `tests/js/rate-update.test.js` drives the
  page's own module through a refused update, an unreachable dashboard, and the retry, against the
  signed fake dashboard the other page tests use. Playwright (`npm run test:browser`) covers the
  page layout with synthetic accounts. It does not complete a live rate fetch, so a browser's own
  network error on that button is not what those tests exercise.

## A standing Grok home signed in before the unified CLI

Grok 2.0 reads the plan with `grok usage --json`. On grok 2.0.6 that command succeeds in a home
that holds a Cursor hub session (`cursor::session` in `auth.json`) and does not rewrite the auth
file, including when the xAI access token has already expired. A standing home whose file has only
the xAI login is reported as not signed in. The CLI is not asked to refresh that login, and the
old agent billing call is not used: grok 2.0 does not implement it, and starting it can refresh a
credential. Sign in again with `usagedash login grok`. Until then the card keeps its last
successful reading. When the working home holds a hub session, the account is whoever
`grok whoami` names (grok 2.0.7, 2026-12-02). That can be a different person from the xAI member
left in the same file: `grok usage` answers for the whoami account, and an earlier reading stored
under the xAI member stays on that member's card. The hub session's own user id is not an account.
The read, and asking who is signed in, run only while that session's token is one the CLI could
send and has more than five minutes left. A hub that cannot be read is not reported as the xAI
member, and a reading is stored under that member only when the hub is confirmed absent before
and after it. The read does not refresh the xAI access token. `grok usage` does not report the prepaid balance the older billing
answer did, so a new reading does not show that line. The background service that command starts
runs in a private directory, so a poll does not seed or close the interactive home's sessions and
does not load its MCP servers. A connector whose saved login has already lost its refresh token
stays signed out until it is authenticated again in Grok. This dashboard does not write that store.

## Gemini quota is read only from standing logins

Gemini is read through Google's Antigravity CLI, `agy -p /usage --output-format json`
(`providers/gemini_cli.py`), verified on agy 1.4.10 on 2026-10-29. That answer starts no conversation
and reports zero turns and zero tokens.

- **No working-login quota reading.** agy keeps no login the dashboard can read without running agy, and
  running it in `~/.gemini` on every poll would load that home's plugins and refresh the working
  session's token. `config._gemini_sources` therefore tracks no default home and refuses
  `mode = "direct"`. A Gemini account's quota card appears only after `usagedash login gemini`.
- **Token counts come from Antigravity's JSONL transcripts.** `scanners/gemini.py` scans
  `.gemini/antigravity-cli/brain/<conversation>/.system_generated/logs/transcript.jsonl` in each
  configured standing home and, on the first Gemini source, in the working home (`~/.gemini`) unless
  it is already configured as a standing home. A shared home uses its standing source's timeline.
  A separate working home is scanned independently of standing-home login-recording holds. Model
  selections inside `<USER_SETTINGS_CHANGE>` blocks are normalized to lowercase slugs. A trailing
  parenthetical effort is dropped (`Gemini 4 Argon (Medium)` becomes `gemini-4-argon`). A response
  `model` field that already includes a hyphenated decoration (`gemini-4-carbon-medium`,
  `gemini-4-hydrogen-tiered-high`) is stored as written. Pricing maps that decoration on the
  Gemini account to the longest published id; the scanner does not rewrite stored names.
  Responses are attributed
  to an unknown model after an explicit selection change to `None`, until another model is selected
  or supplied by the response. Model selections end at their sentence boundary; vendor guidance
  after that sentence is ignored, and decimal version numbers are preserved. Saved parser versions
  trigger a one-time reconciliation of rows produced by older parsing rules. Account attribution uses
  the signed-in email from `.gemini/antigravity-cli/log/cli-*.log` (`applyAuthResult`), falling
  back to the standing home's login timeline when no session log is present.
  Settings blocks are read only after the user-request envelope, so quoted settings in a prompt
  do not change accounting. A changed sign-in-log timeline causes scanned files to be reconciled
  from the beginning, replacing their stored usage rather than adding it twice.
  Gemini verifies a full-prefix SHA-256 digest when resuming a changed transcript, so rewrites
  outside the shared 4 KB tail anchor also replace stored usage. This adds reads proportional to
  transcript size on changed files; unchanged files are skipped. Older cursors are reread once.
  Log modification times stand in for session end times; overlapping sessions or removed logs can
  make historical account attribution approximate. Working-home responses without a usable sign-in
  log remain unattributed. At least one standing Gemini source must be configured to start scanning.
  Unreadable, unsafe, or malformed sign-in evidence holds that home's scan without changing its
  stored usage or cursors; it is not treated as a missing log. Authentication records are identified
  by their source and leading message field before strict header validation; quotes inside unrelated
  messages do not count as authentication evidence. Discovery failures omit raw names.
  Without a configured source, no zero-token Gemini tile is shown; existing usage rows still appear.
- **The account key is the email.** agy names an account only by the email it logs at sign-in
  (`gemini_cli.signed_in_email`), so `external_id` is that email in lower case. An account whose
  Google email changes becomes a new card.
- **Only the Gemini pool blocks.** A bucket whose id starts with `gemini-` is `blocking`. Antigravity's
  Claude and GPT pool is a separate allowance. It is shown, and an unreadable bucket from it is left
  out and counted on the card. An unreadable Gemini bucket fails the reading.
- **A bucket that leaves out `remaining_fraction` is unreadable, not empty or full.** Every bucket seen
  states it, including at `1`. Whether agy omits it at zero, as proto3 JSON can, is not known, so a
  Gemini bucket that leaves it out fails the reading, and another pool's is left out and counted,
  rather than being read as empty or full (the Grok answer did omit its zero: `grok.CreditsConfig`).
- **`/credits` is not read.** It needs a second agy run on every poll, and the consumer account's
  balance it reports is a purchase option, not a limit.
- **The per-home keychain has an empty password** (`home_keychain`). The token in it is protected by the
  owner-only home, as the credential files of the Codex and Grok standing homes are. A password would
  have to be readable by the background agent without a prompt, which protects nothing more.
- **A message agy logs with an embedded newline can put a sign-in-shaped line in the log.**
  `gemini_cli.SIGNED_IN_LOG_PATTERN` finds a sign-in record by its glog header from `server_oauth.go`
  at the start of a line, so the same words quoted inside one line are not a sign-in, and any record it
  finds must read exactly as `SIGNED_IN_FIELDS` or the run is refused. A message carrying a newline
  followed by a forged, well-formed record would still be read. Whether agy writes such a message verbatim is not
  known. It cannot move a reading to another account: a successful `/usage` answer means agy
  signed in, and then that run logs its own record too. A forged record naming the same account
  changes nothing. One naming another account makes the run's sign-ins disagree, and
  `signed_in_email` gives no reading (`NoQuotaDataError`). Parsing glog's line structure further would
  not remove the case, because a forged line is indistinguishable from a real one.
