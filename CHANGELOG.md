# Changelog

All notable changes to this action are documented here. The project follows
[Semantic Versioning](https://semver.org/). The `v1` tag always points to the latest `v1.x.y` release.

## [1.0.0] - 2026-12-05

First public release as a standalone GitHub Action, extracted from the reusable workflow in
`offline-agency/package-skeleton-laravel` (`release-workflow-v1`).

### Added

- Composite action `offline-agency/conventional-release-action@v1`, published on GitHub Marketplace as
  "Offline Agency Conventional Release".
- Version calculation from Conventional Commits since the highest reachable stable `vX.Y.Z` tag, with the same
  rules as the reusable workflow.
- `dry-run` input and `result`, `tag` and `message` outputs.
- Guard step: only a push to the default branch can publish. Pull requests, tag pushes, other branches and Windows
  runners are rejected before any checkout.
- Retries for timeouts, `429` and `5xx` responses from the Releases API. After a failed creation the action checks
  whether GitHub created the release anyway.

### Compatibility

- Tags reserved by the reusable workflow carry the same annotation, so either implementation can complete a release
  that the other started.

[1.0.0]: https://github.com/offline-agency/conventional-release-action/releases/tag/v1.0.0
