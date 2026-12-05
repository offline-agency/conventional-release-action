# Security policy

Report vulnerabilities privately through
[GitHub security advisories](https://github.com/offline-agency/conventional-release-action/security/advisories/new).
Do not open a public issue.

Only the latest `v1` release receives fixes.

## Design notes

- The action runs only its own files from `$GITHUB_ACTION_PATH`. It never executes scripts, hooks or
  dependencies from the consumer repository (`python3 -I`, `core.hooksPath=/dev/null` on push).
- Third-party actions are pinned to full commit SHAs.
- The token is used only for the checkout, the tag push and the Releases API of the current repository.
