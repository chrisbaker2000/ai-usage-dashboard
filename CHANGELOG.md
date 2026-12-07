# Changelog

Versions follow [Semantic Versioning](https://semver.org). `usagedash version` prints the version of
the copy you are running. [Upgrading](docs/upgrading.md) is how a checkout moves to a newer one.
A release is the git tag `v` plus that version, created after the change is on `main`. The notes
for that release are the section below.

## [0.2.0] - 2026-12-07

### Added

- Gemini standing logins through Antigravity's `agy`, each with its own keychain under the standing
  home. Token totals include Gemini transcripts.
- Grok quota is read with `grok usage --json`. A Cursor hub session is attributed to the account
  `grok whoami` names.
- Grok token totals include the agent-host session tree as well as the CLI session tree.
- A Grok quota poll runs its short-lived service in a private directory, so the poll does not seed
  or close sessions in the account home.
- `usagedash version`. `usagedash doctor` prints the same version on its first line.

### Changed

- On-request rate checks read the Claude, OpenAI, Gemini, and xAI pricing pages, including newer
  model ids and dated Claude snapshots.
- An Antigravity model id is priced from the longest published Gemini or Claude id that still names
  the same product.

The database schema stays at version 3. An existing database opens as it is. After you update the
checkout, run `uv sync`, then `usagedash agent install`, then `usagedash open`. The steps and the
reasons are in [Upgrading](docs/upgrading.md).

## [0.1.0] - 2026-11-10

The first public version. It tracks Claude, Codex, and Grok quota windows and reset times, token
use from this Mac's session files, and a retail API cost from the vendors' published short-prompt
rates. It includes standing logins, the signed local page, `usagedash doctor`, and an on-request
rate update through Firecrawl. This version was not given a git tag when it was published. `v0.1.0`
is not a tag to check out.
