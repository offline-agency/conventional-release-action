# Offline Agency Conventional Release

[![CI](https://github.com/offline-agency/conventional-release-action/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/offline-agency/conventional-release-action/actions/workflows/ci.yml)
[![Coverage 100%](https://img.shields.io/badge/coverage-100%25-brightgreen)](.coveragerc)
[![GitHub Marketplace](https://img.shields.io/badge/Marketplace-Offline%20Agency%20Conventional%20Release-blue?logo=github)](https://github.com/marketplace/actions/offline-agency-conventional-release)
[![Latest release](https://img.shields.io/github/v/release/offline-agency/conventional-release-action?sort=semver)](https://github.com/offline-agency/conventional-release-action/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Publish a GitHub Release from the exact commit that passed your CI. The version comes from the
[Conventional Commits](https://www.conventionalcommits.org/) since the last stable tag.

- Works for PHP, Node.js, Python or any other stack, in public and private repositories.
- Needs only the job's `GITHUB_TOKEN`: no personal access token, no Composer or npm dependencies.
- Never runs scripts from your repository. It ships its own Python script, which uses only the standard library.
- Tags exactly the tested SHA, never moves an existing version tag, and finishes interrupted releases when you re-run the job.

## Installation

Add a `release` job to the workflow that runs your tests:

```yaml
  release:
    needs: [test]
    if: github.event_name == 'push' && github.ref == format('refs/heads/{0}', github.event.repository.default_branch)
    runs-on: ubuntu-latest
    permissions:
      contents: write
    concurrency:
      group: conventional-release-${{ github.repository }}
      cancel-in-progress: false
    steps:
      - uses: offline-agency/conventional-release-action@v1
```

You do not need a checkout step: the action checks out your repository by itself.

### Complete example

[`examples/release.yml`](examples/release.yml) is a complete workflow you can copy:

```yaml
name: CI

on:
  push:
    branches: [main]
  pull_request:

permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - name: Run the test suite
        run: echo "Replace with composer test, npm test, make test, ..."

  release:
    needs: [test]
    if: github.event_name == 'push' && github.ref == format('refs/heads/{0}', github.event.repository.default_branch)
    runs-on: ubuntu-latest
    timeout-minutes: 10
    permissions:
      contents: write
    concurrency:
      group: conventional-release-${{ github.repository }}
      cancel-in-progress: false
    steps:
      - uses: offline-agency/conventional-release-action@v1
```

- `needs` lists every job that must pass before publication, for example a PHP or Node.js test matrix.
- The `if` condition keeps the job out of pull requests, tag pushes and other branches. The action checks the
  same condition again and reports `skipped` if it is called anywhere else.
- `concurrency` lets only one publication per repository run at a time. Keep `cancel-in-progress: false`:
  cancelling a job halfway through a publication would leave work for the next run to finish.

## Permissions

| Job | Permission | Why |
| --- | --- | --- |
| Workflow default | `contents: read` | Ordinary CI jobs only read code. |
| `release` | `contents: write` | Push the version tag and create the GitHub Release. |

The action uses `${{ github.token }}` by default. Personal access tokens are not needed. Tags and releases created
with `GITHUB_TOKEN` do not trigger other workflows. If you need a follow-up workflow on `release: published`,
pass a GitHub App token through the `token` input.

If a ruleset protects `v*` tags, allow GitHub Actions to create them.

## Inputs and outputs

| Input | Default | Description |
| --- | --- | --- |
| `token` | `${{ github.token }}` | Token for the checkout, the tag push and the Releases API. |
| `dry-run` | `false` | Compute and report the next version without pushing a tag or creating a release. |

| Output | Description |
| --- | --- |
| `result` | `released`, `already-released`, `no-release`, `superseded`, `not-on-branch`, `manual-tag`, `skipped` or `dry-run`. |
| `tag` | The version that was published or would be published, or the tag that blocked publication. Empty otherwise. |
| `message` | A one-line explanation, also written to the job summary. |

```yaml
    steps:
      - id: release
        uses: offline-agency/conventional-release-action@v1
      - if: steps.release.outputs.result == 'released'
        run: echo "Published ${{ steps.release.outputs.tag }}"
```

## Version policy

The action reads every commit since the highest stable `vMAJOR.MINOR.PATCH` tag reachable from the tested commit.
The first release starts from `0.0.0`. The largest bump in the range wins.

| Commits in the range | Next version |
| --- | --- |
| A breaking header such as `feat(api)!:` or a `BREAKING CHANGE:` / `BREAKING-CHANGE:` footer | Major from 1.0.0 onwards, minor before 1.0.0 |
| `feat:` | Minor |
| `fix:`, `perf:`, `refactor:`, `revert:` | Patch |
| Only `docs:`, `test:`, `ci:`, `chore:`, `style:`, `build:` or non-conventional messages | No release |

- Scopes are supported: `fix(parser): ...`. Types are lowercase.
- Footers can span several lines. A footer counts only if it starts a line.
- Tags are compared numerically, so `v2.10.0` is newer than `v2.9.9`. Annotated and lightweight tags both count.
- Prerelease tags (`v2.0.0-rc.1`), floating tags (`v1`) and malformed tags (`v01.2.3`, `2.0.0`) are ignored.
- With squash merges, the squashed commit's subject (normally the pull request title) decides the bump.

### Promoting to 1.0.0

Before 1.0.0, breaking changes bump the minor version. When your API is stable, create the `v1.0.0` release
yourself:

1. Merge your last change and let the release job finish.
2. Create a `v1.0.0` release in GitHub Releases on the latest default-branch commit, or push a `v1.0.0` tag there.

The action leaves manually tagged commits alone (`manual-tag`). From then on, breaking changes bump the major version.

## Retries and safety

The action follows these steps:

1. It checks that the run is a push to the default branch, then checks out the tested SHA with full history and
   tags into the reserved `.conventional-release` directory of the workspace.
2. It skips a commit that is no longer on the default branch, and a run that an existing release has superseded.
   An old run that starts late never publishes over a newer release.
3. It reserves the version by pushing an annotated tag at the tested SHA. The push never uses force, so an existing
   tag on another commit makes the run fail instead of moving the tag.
4. It asks GitHub for a release with generated notes.

**Re-running a failed job completes the release.** If the API call failed after the tag was pushed, the next run
on that commit recognises the action's own tag and creates the missing release. A release that already exists
is left as it is. When an older release is repaired after a newer one, the newer release stays marked as latest.

Before writing, the action looks up the release. A `404` means the release does not exist yet. Timeouts, `429`
and `5xx` responses are retried up to three times. Any other answer stops the run. Then it looks again before
reporting a failure, because GitHub may have created the release despite the error.

The action never changes maintainers' work:

- A commit that already has a version tag without the action's annotation is reported as `manual-tag`.
- A draft or prerelease on the computed tag stops the run. Publish or delete it in GitHub Releases, then re-run the job.
- A tag with the computed name on another commit stops the run with an error.

## Supported runners

| Runner | Status |
| --- | --- |
| GitHub-hosted `ubuntu-*` | Supported, tested in CI |
| GitHub-hosted `macos-*` | Supported, tested in CI |
| Self-hosted Linux or macOS with `bash`, `git` and Python 3.9+ | Supported |
| Windows | Not supported. The action fails with a clear message. |

The action needs GitHub.com. GitHub Enterprise Server is untested.

## Limitations

- Only stable `vX.Y.Z` releases are created. Prereleases and other tag formats remain manual.
- A release can be published only from a push to the default branch, not from `workflow_dispatch`, a schedule or a
  maintenance branch.
- The checkout fetches the full history and all tags. On very large repositories this adds time to the job.
- Release notes come from GitHub's automatic generator. Customise them with
  [`.github/release.yml`](https://docs.github.com/en/repositories/releasing-projects-on-github/automatically-generated-release-notes).
- Every push to the default branch with a releasable commit produces a release. Batch changes in a pull request
  if you want fewer releases.

## Versioning of this action

Use `@v1` to receive compatible fixes and features automatically, or pin a full commit SHA for maximum
reproducibility. Every release is immutable. `v1` moves only to compatible releases. Breaking changes ship as `v2`.
See [CHANGELOG.md](CHANGELOG.md) and [docs/maintaining.md](docs/maintaining.md).

## Migrating from the reusable workflow

If you call `offline-agency/package-skeleton-laravel/.github/workflows/release.yml@release-workflow-v1`, see
[docs/migration.md](docs/migration.md). The two implementations share the tag annotation, so either one can finish
a release started by the other.

## Development

```sh
python3 -m pip install -r requirements-dev.txt
python3 -m coverage run -m unittest discover -s tests -t . -v
python3 -m coverage report   # fails below 100%
```

The tests create real temporary Git repositories and simulate the GitHub Releases API. They need Python 3.11+ and Git.
The action itself runs on Python 3.9+.

`tests/test_blind.py` is a black-box suite written by a separate agent that saw only this README and
[`tests/BLIND_CONTRACT.md`](tests/BLIND_CONTRACT.md), never the implementation. Keep it passing. When the
documented behaviour changes, regenerate it from the updated documents instead of editing it to match the code.

## License

[MIT](LICENSE) © Offline Agency S.r.l.
