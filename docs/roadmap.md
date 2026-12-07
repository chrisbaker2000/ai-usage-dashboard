# Roadmap

Snapshot: 2026-12-07. These statements describe package version 0.2.0. Delivery status below comes
from the code on `main` and from [CLAUDE.md](../CLAUDE.md). What changed since 0.1.0 is in
[CHANGELOG.md](../CHANGELOG.md).

## Available now

On a checkout of `main`, installed with `usagedash agent install` and opened with
`usagedash open`:

- Quota and reset times for Claude, Codex, Grok, and Gemini subscription accounts signed in
  on this Mac, with stay/switch/wait advice for Claude, Codex, and Grok. The Gemini chip is
  No data, because the working Gemini login is not read.
- Token totals and a retail API cost estimate from this Mac's session files, including Gemini
  transcripts.
- An on-request refresh of the Claude, OpenAI, Gemini, and xAI short-prompt rates through
  Firecrawl.
- Standing logins so an extra account can be read without switching the working CLI login.

The limits of that behaviour are in [Known limitations](known-limitations.md). Extra accounts are
added on each Mac with `usagedash login`. That is setup, documented in
[Usage](usage.md#add-an-account), and it is not a scheduled code change.

## In progress

No product change beyond 0.2.0 is recorded here. An open pull request is a proposal until it is
on `main`.

## Not built

A view from another computer. [CLAUDE.md](../CLAUDE.md) records the boundary: a GCP-hosted view
would need this Mac to push readings, and that push is not built. This is a recorded limit, not
a commitment or a date.
