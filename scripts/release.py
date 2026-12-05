"""Publish a stable GitHub Release for the tested default-branch commit.

The script runs inside a full clone of the consumer repository. It reads
Conventional Commits since the highest reachable stable ``vX.Y.Z`` tag, reserves
the next version by pushing an annotated tag at the tested SHA and asks GitHub
to create a release with generated notes. Re-running it completes a release that
was interrupted after the tag was pushed.

It only uses the Python standard library and Git, and never runs code from the
consumer repository.
"""

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


STABLE_TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
HEADER = re.compile(r"^([a-z]+)(?:\([^)]+\))?(!)?:")
BREAKING = re.compile(r"^BREAKING[ -]CHANGE:[ \t]*\S", re.MULTILINE)
PATCH_TYPES = {"fix", "perf", "refactor", "revert"}
# Shared with the original reusable workflow, so tags reserved by either
# implementation can be completed by the other during the transition.
MARKER = "Release-Workflow: Offline Agency Conventional Commits"
TRANSIENT = {408, 429, 500, 502, 503, 504}
# URLError covers DNS and connection failures; TimeoutError covers a response
# that stops arriving after the request was sent.
NETWORK = (URLError, TimeoutError)
BOT = ("github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com")


@dataclass(frozen=True)
class Outcome:
    result: str
    message: str
    tag: str = ""


def git(*args):
    return subprocess.check_output(["git", *args]).decode("utf-8", errors="replace")


def ancestor(commit, descendant):
    command = ["git", "merge-base", "--is-ancestor", commit, descendant]
    status = subprocess.run(command).returncode
    if status not in (0, 1):
        raise subprocess.CalledProcessError(status, command)
    return status == 0


def version(tag):
    return tuple(map(int, tag[1:].split(".")))


def stable_tags(*filters):
    tags = git("tag", *filters).splitlines()
    versions = (t for t in tags if STABLE_TAG.fullmatch(t))
    return sorted(versions, key=version, reverse=True)


def bump_level(revisions):
    """Return 3 for breaking, 2 for feat, 1 for patch types, 0 otherwise."""
    # NUL-delimited subject/body pairs also handle multiline and merged commits.
    parts = git("log", "-z", "--format=%s%x00%b", revisions).split("\0")
    bump = 0
    for subject, body in zip(parts[::2], parts[1::2]):
        header = HEADER.match(subject)
        if BREAKING.search(body) or (header and header[2]):
            return 3
        if header and header[1] == "feat":
            bump = 2
        elif header and header[1] in PATCH_TYPES:
            bump = max(bump, 1)
    return bump


def next_tag(previous, sha):
    bump = bump_level(f"{previous}..{sha}" if previous else sha)
    major, minor, patch = version(previous) if previous else (0, 0, 0)
    if bump == 3 and major:
        return f"v{major + 1}.0.0"
    if bump >= 2:
        return f"v{major}.{minor + 1}.0"
    if bump == 1:
        return f"v{major}.{minor}.{patch + 1}"
    return None


class Releases:
    """Minimal client for the GitHub Releases REST API."""

    def __init__(self, base_url, token, attempts=3, wait=time.sleep):
        self.base_url = base_url
        self.token = token
        self.attempts = attempts
        self.wait = wait

    def request(self, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        request = Request(self.base_url + path, data=data, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "conventional-release-action",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        with urlopen(request, timeout=30) as response:
            return json.load(response)

    def retrying(self, call):
        """Retry transient failures. 404, 403 and 422 are answers, not outages."""
        attempt = 1
        while True:
            try:
                return call()
            except HTTPError as error:
                if error.code not in TRANSIENT or attempt >= self.attempts:
                    raise
            except NETWORK:
                if attempt >= self.attempts:
                    raise
            self.wait(2 ** attempt)
            attempt += 1

    def published(self, tag):
        try:
            release = self.retrying(lambda: self.request(f"/releases/tags/{tag}"))
        except HTTPError as error:
            if error.code == 404:
                return False
            raise
        if release.get("draft") or release.get("prerelease"):
            raise ValueError(f"{tag} has a draft or prerelease. Check it in GitHub Releases.")
        return True

    def ensure(self, tag, sha, latest):
        # Look before writing: a lookup that fails for any reason other than 404
        # stops the run, so an outage never turns into a duplicate release.
        if self.published(tag):
            return Outcome("already-released", f"{tag} is already published.", tag)
        try:
            self.request("/releases", {
                "tag_name": tag,
                "name": tag,
                "target_commitish": sha,
                "generate_release_notes": True,
                "make_latest": "true" if latest else "false",
            })
        except NETWORK as error:
            # A lost response, a timeout or a 5xx may hide a release that GitHub
            # created anyway, and 422 means one already exists. Check before giving up.
            if isinstance(error, HTTPError) and error.code != 422 and error.code not in TRANSIENT:
                raise
            if not self.published(tag):
                raise
        return Outcome("released", f"Published {tag}.", tag)


def annotated_by_us(tag):
    lines = git("for-each-ref", "--format=%(objecttype)%0a%(contents)", f"refs/tags/{tag}").splitlines()
    return bool(lines) and lines[0] == "tag" and MARKER in lines[1:]


def run(sha, branch, releases, dry_run=False):
    if git("rev-parse", "HEAD").strip() != sha:
        raise ValueError("The checkout does not match the tested commit.")
    branch_ref = f"refs/remotes/origin/{branch}"
    if not ancestor(sha, branch_ref):
        return Outcome("not-on-branch", "Skipped a commit that is no longer on the default branch.")

    history = stable_tags("--merged", branch_ref)
    latest = history[0] if history else None
    existing = stable_tags("--points-at", sha)
    if existing:
        for tag in existing:
            if annotated_by_us(tag):
                if dry_run:
                    return Outcome("dry-run", f"Would make sure {tag} is published.", tag)
                return releases.ensure(tag, sha, latest=(tag == latest))
        return Outcome("manual-tag", "The commit already has a manually managed version tag.", existing[0])

    if latest and not ancestor(f"refs/tags/{latest}", sha):
        return Outcome("superseded", f"Skipped a run superseded by {latest}.", latest)
    tag = next_tag(latest, sha)
    if not tag:
        return Outcome("no-release", "No releasable commits.")
    if git("tag", "--list", tag).strip():
        raise ValueError(f"{tag} already exists outside this release history.")
    if dry_run:
        return Outcome("dry-run", f"Would publish {tag}.", tag)

    # Creating the ref without force reserves the version. A retry can recognize
    # our annotation and finish the release even if the API call was interrupted.
    git("-c", f"user.name={BOT[0]}", "-c", f"user.email={BOT[1]}",
        "tag", "-a", tag, sha, "-m", f"Release {tag}", "-m", MARKER)
    git("-c", "core.hooksPath=/dev/null", "push", "--quiet", "origin", f"refs/tags/{tag}")
    return releases.ensure(tag, sha, latest=True)


def describe(error):
    if isinstance(error, HTTPError):
        hint = ""
        if error.code in (401, 403):
            hint = " Grant `contents: write` to the release job."
        return f"GitHub API returned HTTP {error.code} for {error.url}.{hint}"
    return str(error)


def write_outputs(outcome, environ):
    path = environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"result={outcome.result}\ntag={outcome.tag}\nmessage={outcome.message}\n")
    summary = environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(f"### Conventional release\n\n{outcome.message}\n")


def main(environ):
    api = f"{environ['GITHUB_API_URL']}/repos/{environ['GITHUB_REPOSITORY']}"
    releases = Releases(api, environ["GH_TOKEN"])
    dry_run = environ.get("RELEASE_DRY_RUN", "false").lower() == "true"
    try:
        outcome = run(environ["GITHUB_SHA"], environ["RELEASE_BRANCH"], releases, dry_run)
    except (ValueError, subprocess.CalledProcessError, *NETWORK) as error:
        return f"Release failed: {describe(error)}"
    print(outcome.message)
    write_outputs(outcome, environ)
    return None


if __name__ == "__main__":
    sys.exit(main(os.environ))
