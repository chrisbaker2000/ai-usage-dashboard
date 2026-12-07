# Development

Changes go through a pull request to `main`. The license is [MIT](../LICENSE). How to report a
vulnerability is in [SECURITY.md](../SECURITY.md). The code of conduct is
[CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md). How to propose a change is in
[CONTRIBUTING.md](../CONTRIBUTING.md). Branch protection for `main` is described in
[Maintaining](maintaining.md).

The product behaviour those changes must keep describing is in the [documentation index](README.md).
When a change alters behaviour, setup, commands, configuration, architecture, or what is available
versus planned, update the matching page in the same change:

| Change                                                               | Page                                      |
| -------------------------------------------------------------------- | ----------------------------------------- |
| What the project is, or the first-run steps                          | [README](../README.md)                    |
| The page, accounts, commands, or update steps                        | [Usage](usage.md) and the README          |
| How an existing checkout moves to a new version                      | [Upgrading](upgrading.md)                 |
| The version people are running                                       | [Changelog](../CHANGELOG.md)              |
| Settings, environment variables, or on-disk files                    | [Configuration](configuration.md)         |
| Components, data flow, or trust boundaries                           | [Architecture](architecture.md)           |
| Checks, layout, or how to contribute                                 | this page and [CONTRIBUTING.md](../CONTRIBUTING.md) |
| What is available, in progress, or not built                         | [Roadmap](roadmap.md)                     |
| A deliberate limitation, or an approach that was tried and withdrawn | [Known limitations](known-limitations.md) |
| Screenshots, the social preview, or a release tag                    | [Maintaining](maintaining.md)             |

[CLAUDE.md](../CLAUDE.md) holds the constraints that coding agents load on every session. Update it
when a constraint changes. Do not paste these guides into it.

A user-visible release bumps `usagedash.__version__` and the version in `pyproject.toml` together,
adds a section to the changelog, and says in [Upgrading](upgrading.md) when the database or the
restart steps change. The git tag is created after that commit is on `main`.

## Checks

From the repository directory, after `uv sync` and `npm ci`:

```bash
.venv/bin/python -m pytest --cov=usagedash --cov-branch
.venv/bin/ruff check src tests
.venv/bin/ruff format --check src tests
.venv/bin/mypy
npm test
npm run format:check
npm run test:browser
```

`mypy` is strict and covers `src`. `npm test` runs `tests/js/*.test.js` with `node --test`. The
page has no build step and no runtime dependencies. `npm run format:check` checks the page, its
tests, and the workflow files with the locked Prettier version.
`tests/test_docs.py` checks that the README and the pages under `docs/` link to files and headings
that exist.

`npm run test:browser` runs Playwright against the page in `tests/browser/`, in both appearance
modes and on a narrow screen, with synthetic accounts. The Check rates button is also covered in
Node (`tests/js/rate-update.test.js`). The automated tests do not complete a live vendor sign-in.
`usagedash login` remains the way to add an account.

After a Python change, run `.venv/bin/usagedash agent install` so the loaded agent picks it up.
After a static-file change, run `.venv/bin/usagedash open` again. The page file inlines the
stylesheet and the modules.

GitHub Actions runs the Python checks and the page-script checks on macOS, and the browser tests
on Linux (`.github/workflows/ci.yml`). Sign-in tests resolve `claude`, `codex`, `grok`, and `agy`
on `PATH` before they mock the process. The workflow puts an inert stand-in for each name on
`PATH`.

## Layout

| Path                        | What it is                                       |
| --------------------------- | ------------------------------------------------ |
| `src/usagedash/`            | The `usagedash` package.                         |
| `src/usagedash/static/`     | The page: HTML, CSS, and ES modules.             |
| `src/usagedash/providers/`  | Quota readers, direct mode and CLI mode.         |
| `src/usagedash/scanners/`   | Session-file token scanners.                     |
| `tests/`                    | Python tests, fakes, and `tests/js/`.            |
| `tests/browser/`            | Playwright tests and the synthetic demo API.     |
| `docs/`                     | The user and contributor guides.                 |
| `pyproject.toml`, `uv.lock` | Python 3.13 package and the locked dependencies. |
| `package.json`              | Page tests, formatting, and Playwright.          |

A module-level map is in [Architecture](architecture.md#repository-map) and in
[CLAUDE.md](../CLAUDE.md).

## Trying a branch safely

The installed agent and the real database live under
`~/Library/Application Support/ai-usage-dashboard`. A schema change on a branch migrates that
database the first time the new code opens it, and the `main` agent then refuses to start. Point
a trial run at another directory you own:

```bash
export USAGEDASH_DATA_DIR="$HOME/Library/Application Support/ai-usage-dashboard-scratch"
```

`usagedash collect` and `usagedash serve` in that shell create and use the scratch store.
`agent install` in that shell would point the launchd agent at the scratch directory, so leave
the installed agent alone unless you intend to replace it. Remove the scratch directory when
the trial is over.
