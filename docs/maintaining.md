# Maintaining the project

## GitHub configuration

The public repository uses these settings, verified on 2026-10-20:

- An active `Protect main` ruleset requires a PR, passing `test` and `browser` checks from GitHub
  Actions, and resolved review threads. The branch must be up to date. Force pushes and branch
  deletion are blocked, with no bypass actors. The approval count is zero for a solo maintainer;
  PRs and checks are still required.
- Secret scanning, push protection, private vulnerability reporting, Dependabot alerts, and
  Dependabot security updates are enabled.
- CodeQL default setup scans Python, JavaScript/TypeScript, and GitHub Actions with the default suite.
- Actions default to read-only permissions and cannot approve PRs. All external contributors need
  approval before their fork PR workflows run.
- Merged branches are deleted automatically. Squash merges use the PR title and body.

`.github/dependabot.yml` schedules weekly updates for Python (`uv`), development npm packages, and
GitHub Actions. Keep action references pinned to full commit SHAs with a readable version comment.
The static dashboard has no npm runtime dependencies.

When changing CI job names, update the required status checks in the ruleset at the same time.

## Before sharing a release

1. Run the checks in `CONTRIBUTING.md`, including browser tests for a page change.
2. Build the distribution with `uv build` and check that the wheel contains the static page assets.
3. Review dependency alerts and the latest CodeQL run. Investigate every open security finding.
4. Scan reachable Git history with `gitleaks git . --log-opts=--all --redact=100`.
5. Regenerate README screenshots with `npm run screenshot` when the design changes. These use only
   synthetic accounts. Never commit a live screenshot, private bootstrap page, database, or login home.
6. Merge through a PR. The version in `src/usagedash/__init__.py`, `pyproject.toml`, and the newest
   `CHANGELOG.md` heading are the same string. After that commit is on `main`, create the git tag
   `v` plus that version. The GitHub release notes are that changelog section. Do not tag a pull
   request branch.

The repository is the installation source. No package registry publishing or hosted dashboard is configured.

## Shared-link preview

The README screenshots and GitHub's social preview are separate. `npm run screenshot` also builds
`docs/images/social-preview.png` from the code-native card in `tests/browser/social-preview.html`.
The card is 1280×640, below 1 MB, and uses synthetic readings with the dashboard's own stylesheet.
Browser tests render the card on every run. A generated `social-preview.json` binds the committed
image to the card source and stylesheet hashes, so changes to either require `npm run screenshot`
before CI passes. Commit the PNG and manifest together; rendering may differ slightly by OS fonts.

Upload that image in repository **Settings → General → Social preview → Edit**. Committing the file
does not update this setting. Verify that the public repository page's `og:image` and `twitter:image`
point to the uploaded asset and that it returns an image successfully without authentication.

Reddit and other platforms may cache a failed or older preview. Check a fresh draft after replacing
the image. Each platform controls whether it displays a link card; a custom image cannot force an
embed in every app, post type, or community.
