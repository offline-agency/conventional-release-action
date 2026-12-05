# Test contract for the release module (implementation is NOT provided)

You write black-box tests. You must not look for, read or guess the implementation source.
Base your expectations ONLY on README.md and this contract.

Module: `scripts.release` (import with `from scripts import release`). It will be available on
`sys.path` when your tests run from the repository root with:
`python3 -m unittest discover -s tests -t .`

## Public interface

- `release.Outcome(result: str, message: str, tag: str = "")` — frozen dataclass, compares by value.
  `result` is one of: released, already-released, no-release, superseded, not-on-branch, manual-tag, dry-run.
- `release.git(*args) -> str` — runs `git` in the current working directory and returns stdout.
- `release.run(sha: str, branch: str, releases, dry_run: bool = False) -> Outcome`
  - Must be called with the current working directory inside a clone whose `origin` remote holds
    branch `branch` (remote-tracking ref `refs/remotes/origin/<branch>` must be up to date: call
    `git fetch --tags origin` before `run`). `sha` must equal the checked-out HEAD, otherwise ValueError.
  - On release it creates an annotated tag at `sha`, pushes it to `origin`, then calls
    `releases.ensure(tag, sha, latest=<bool>)` and returns its result.
  - Raises ValueError when the computed tag already exists on another commit;
    raises `subprocess.CalledProcessError` when the push of the tag is rejected by the remote.
- `release.Releases(base_url, token, attempts=3, wait=time.sleep)`
  - `.request(path, payload=None)` performs one HTTP call (GET when payload is None, POST otherwise)
    and returns parsed JSON; raises `urllib.error.HTTPError` / `URLError`. Patch THIS method to simulate GitHub.
  - Paths used: GET `/releases/tags/<tag>` (404 = no release); POST `/releases` with JSON keys
    `tag_name`, `name`, `target_commitish`, `generate_release_notes` (True), `make_latest` ("true"/"false").
  - `.published(tag) -> bool`, `.ensure(tag, sha, latest) -> Outcome`.
  - Transient errors (timeouts/URLError, 408, 429, 5xx) on the lookup are retried up to `attempts`
    times calling `wait(seconds)` between attempts; other errors are not retried.
  - A release that is a draft or prerelease makes `published` raise ValueError.
- `release.main(environ: dict) -> str | None` — reads GITHUB_API_URL, GITHUB_REPOSITORY, GITHUB_SHA,
  RELEASE_BRANCH, GH_TOKEN, optional RELEASE_DRY_RUN ("true"), GITHUB_OUTPUT, GITHUB_STEP_SUMMARY.
  Returns None on success (writes `result=`, `tag=`, `message=` lines to GITHUB_OUTPUT) or an error
  string starting with "Release failed:".

## Test environment rules

- Use real temporary Git repositories (a bare `origin.git` plus a clone), never mock git.
- Disable commit/tag signing in the test repos and set user.name/user.email locally.
- Python 3.11+, standard library only (unittest). No network access.
