# Upgrading

The dashboard is installed from a git checkout, not from a package registry. Updating means moving
that checkout forward and then restarting the agent so it runs the new code.

## See which version you are running

From the repository directory:

```bash
.venv/bin/usagedash version
```

That prints `usagedash` and the version, for example `usagedash 0.2.0`. `usagedash doctor` prints
the same version on its first line. The version is the package version in this checkout. It is also
the newest heading in [CHANGELOG.md](../CHANGELOG.md).

A checkout that is behind `main` still reports the version it contains, which can be older than the
version on the repository's default branch.

## Update a checkout

Use the repository directory, the one that contains `pyproject.toml`. The usual path is
`~/Developer/ai-usage-dashboard`.

1. Confirm this checkout is the public repository and that it has no local commits or uncommitted
   changes. The update prompt in the [README](../README.md#upgrade) does that before it merges. A
   checkout with your own commits, or a remote that is not
   `https://github.com/chrisbaker2000/ai-usage-dashboard.git`, should not be fast-forwarded over.
2. Fast-forward to `origin/main`. Do not use `git pull`: a pull can merge a branch you do not have,
   and printing the remote address can expose a credential stored in it.
3. Install the locked dependencies with `uv sync`.
4. Replace the running agent with `.venv/bin/usagedash agent install`.
5. Read `.venv/bin/usagedash doctor`. Fix the first `FAIL` using
   [Troubleshooting](../README.md#troubleshooting), then install and run doctor again.
6. Run `.venv/bin/usagedash open` so the browser gets the new page.

```bash
git fetch origin main
git merge --ff-only origin/main
uv sync
.venv/bin/usagedash version
.venv/bin/usagedash agent install
.venv/bin/usagedash doctor
.venv/bin/usagedash open
```

Run `version` after `uv sync`. The command is part of the new code, and `uv sync` is what puts that
code on the `usagedash` command.

Read the matching section of [CHANGELOG.md](../CHANGELOG.md) for what that version changed. A
`FAIL` from doctor is the thing to fix before treating the update as finished.

## What the update does to a running dashboard

`agent install` replaces the launchd agent. Until it does, the agent keeps running the code it
started with, including after you have updated the checkout. `open` rewrites the private page. The
page file inlines the stylesheet and the scripts, so a browser reload keeps the previous page.

Your database, config file, standing-login homes, and logs stay where they are. Updating does not
sign you out and does not delete `~/Library/Application Support/ai-usage-dashboard`.

## The database

The schema is version 3. A newer checkout moves an older database forward the first time a command
opens it. A checkout from before a schema change refuses a database that a newer checkout has
already migrated, and the agent then will not start.

This 0.2.0 update does not change the schema. A database written by 0.1.0 opens as it is.

Try an unmerged branch against a scratch data directory, and leave the real directory on the code
the installed agent runs. The steps are in
[Development](development.md#trying-a-branch-safely).

## Releases

Each release is a git tag, `v` plus the version `usagedash version` prints, created after that
version is on `main`. The tag for this version is `v0.2.0`. There is no `v0.1.0` tag: 0.1.0 is the
version the repository published before tags existed, and the changelog records what that version
contained. Release notes are the changelog section for that version. Installing from the
repository's default branch, then running the steps above, is the upgrade. Checking out a tag is
the same code as the commit that tag names. It is not a separate install.
