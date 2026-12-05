"""Regression tests for scripts/release.py against real temporary Git repositories.

Each test owns a bare ``origin.git`` and a clone. The GitHub Releases API is
simulated in memory, and every simulated creation checks that the tag really
exists in the bare remote at the requested commit.
"""

import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from scripts import release


def http_error(path, code):
    return HTTPError(path, code, "simulated", {}, io.BytesIO(b"{}"))


class GitCase(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = root
        subprocess.run(["git", "init", "--quiet", "--bare", "-b", "main", root / "origin.git"], check=True)
        project = root / "project"
        subprocess.run(["git", "clone", "--quiet", str(root / "origin.git"), str(project)], check=True,
                       stderr=subprocess.DEVNULL)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(project)
        release.git("config", "user.email", "developer@example.test")
        release.git("config", "user.name", "Developer")
        release.git("config", "tag.gpgSign", "false")
        release.git("config", "commit.gpgSign", "false")
        self.base = self.commit("chore: initialize")
        self.releases = {}
        self.posts = []
        self.gets = 0
        self.fail_post = None
        self.fail_get = None
        self.create_despite_failure = False
        self.waits = []
        self.api = release.Releases("https://api.example.test/repos/owner/project", "test-token",
                                    wait=self.waits.append)
        self.enterContext(patch.object(self.api, "request", side_effect=self.api_request))

    def api_request(self, path, payload=None):
        if payload is None:
            self.gets += 1
            if self.fail_get:
                raise self.fail_get(path)
            tag = path.removeprefix("/releases/tags/")
            if tag not in self.releases:
                raise http_error(path, 404)
            return self.releases[tag]
        self.assertEqual(path, "/releases")
        tag = payload["tag_name"]
        # The real tag must already exist in the bare remote at the tested SHA.
        remote_sha = self.remote("rev-parse", f"{tag}^{{commit}}")
        self.assertEqual(remote_sha, payload["target_commitish"])
        self.assertTrue(payload["generate_release_notes"])
        if self.fail_post:
            if self.create_despite_failure:
                self.releases[tag] = dict(payload)
            raise self.fail_post(path)
        if tag in self.releases:
            raise http_error(path, 422)
        self.posts.append(payload)
        self.releases[tag] = dict(payload)
        return payload

    def remote(self, *args):
        return release.git(f"--git-dir={self.root / 'origin.git'}", *args).strip()

    def commit(self, subject, body=None, branch="main"):
        args = ["commit", "--allow-empty", "--quiet", "-m", subject]
        if body:
            args.extend(["-m", body])
        release.git(*args)
        release.git("push", "--quiet", "origin", f"HEAD:refs/heads/{branch}")
        return release.git("rev-parse", "HEAD").strip()

    def outcome(self, sha=None, dry_run=False):
        if sha:
            release.git("checkout", "--detach", "--quiet", sha)
        release.git("fetch", "--quiet", "--tags", "origin")
        return release.run(release.git("rev-parse", "HEAD").strip(), "main", self.api, dry_run)

    def publish(self, sha=None):
        return self.outcome(sha).message


class VersionRules(GitCase):
    def test_docs_and_ci_only(self):
        for kind in ("docs", "test", "ci", "chore", "style", "build"):
            self.commit(f"{kind}: housekeeping")
        self.assertEqual(self.publish(), "No releasable commits.")
        self.assertFalse(self.posts)

    def test_unrecognised_and_free_text_subjects_are_skipped(self):
        for subject in ("Update README", "Feat: capitalised", "feature: typo", "fix without colon",
                        'Revert "feat: something"'):
            self.commit(subject)
        self.assertEqual(self.outcome().result, "no-release")

    def test_initial_patch_and_scoped_feature(self):
        self.commit("fix(api): recover timeout")
        self.assertEqual(self.publish(), "Published v0.0.1.")
        self.commit("feat(ui): add export")
        self.assertEqual(self.publish(), "Published v0.1.0.")

    def test_newest_releasable_commit_need_not_be_last(self):
        self.commit("fix: repair parser")
        self.commit("feat: introduce parser")
        self.commit("docs: update examples")
        self.assertEqual(self.publish(), "Published v0.1.0.")

    def test_mixed_commits_take_the_largest_bump(self):
        self.commit("feat: first stable feature")
        release.git("tag", "-a", "v1.0.0", "-m", "Promote to 1.0")
        release.git("push", "--quiet", "origin", "v1.0.0")
        self.commit("fix: a")
        self.commit("feat(search): b")
        self.commit("perf: c")
        self.commit("docs: d")
        self.assertEqual(self.publish(), "Published v1.1.0.")

    def test_breaking_policy_and_manual_one_point_zero(self):
        self.commit("feat(api)!: replace endpoint")
        self.assertEqual(self.publish(), "Published v0.1.0.")
        self.commit("chore: stable API")
        release.git("tag", "v1.0.0")
        release.git("push", "--quiet", "origin", "v1.0.0")
        self.assertIn("manually managed", self.publish())
        self.commit("refactor: rename", "Details.\n\nBREAKING CHANGE: update client calls.")
        self.assertEqual(self.publish(), "Published v2.0.0.")
        self.commit("fix: update", "BREAKING-CHANGE: remove the old wire format.")
        self.assertEqual(self.publish(), "Published v3.0.0.")

    def test_breaking_before_one_point_zero_bumps_minor(self):
        self.commit("fix: x")
        self.publish()
        self.commit("chore!: drop PHP 8.1")
        self.assertEqual(self.publish(), "Published v0.1.0.")

    def test_multiline_footers(self):
        body = ("Explain the change.\n\nReviewed-by: Someone\n"
                "BREAKING CHANGE: the configuration key moved.\n"
                "  Update `release.php` before upgrading.\n"
                "Refs: #42")
        self.commit("feat: v1 groundwork")
        release.git("tag", "v1.4.2")
        release.git("push", "--quiet", "origin", "v1.4.2")
        self.commit("fix(config): rename key", body)
        self.assertEqual(self.publish(), "Published v2.0.0.")

    def test_breaking_change_must_start_a_footer_line(self):
        self.commit("fix: mention", "This is not a BREAKING CHANGE: it only mentions the words.\n"
                                    "BREAKING CHANGE:\n")
        self.assertEqual(self.publish(), "Published v0.0.1.")

    def test_all_patch_types(self):
        for index, kind in enumerate(("perf", "refactor", "revert", "fix"), start=1):
            with self.subTest(kind=kind):
                self.commit(f"{kind}(core): change")
                self.assertEqual(self.publish(), f"Published v0.0.{index}.")

    def test_strict_stable_tags_and_numerical_order(self):
        for tag in ("v2.9.9", "v2.10.0", "v8.0.0-rc.2", "v09.0.0", "v2", "nightly", "2.11.0", "v3.0"):
            release.git("tag", tag)
        self.commit("fix: retain compatibility")
        self.assertEqual(self.publish(), "Published v2.10.1.")

    def test_annotated_and_lightweight_baselines(self):
        release.git("tag", "v0.3.0")
        self.commit("chore: tidy")
        release.git("tag", "-a", "v0.4.0", "-m", "Manual annotated release")
        release.git("push", "--quiet", "origin", "--tags")
        self.commit("fix: patch on annotated baseline")
        self.assertEqual(self.publish(), "Published v0.4.1.")

    def test_tags_off_the_default_branch_are_not_a_baseline(self):
        release.git("switch", "--quiet", "-c", "maintenance")
        self.commit("fix: backport", branch="maintenance")
        release.git("tag", "v5.0.1")
        release.git("push", "--quiet", "origin", "v5.0.1")
        release.git("switch", "--quiet", "main")
        self.commit("fix: mainline")
        self.assertEqual(self.publish(), "Published v0.0.1.")


class Publication(GitCase):
    def test_tag_is_annotated_on_the_tested_commit(self):
        sha = self.commit("feat: ship")
        self.assertEqual(self.outcome(), release.Outcome("released", "Published v0.1.0.", "v0.1.0"))
        self.assertEqual(self.remote("cat-file", "-t", "v0.1.0"), "tag")
        self.assertEqual(self.remote("rev-parse", "v0.1.0^{commit}"), sha)
        self.assertIn(release.MARKER, self.remote("tag", "-l", "--format=%(contents)", "v0.1.0"))
        self.assertEqual(self.posts[0]["make_latest"], "true")

    def test_successful_rerun_is_idempotent(self):
        self.commit("feat: ship")
        self.publish()
        self.assertEqual(self.outcome().result, "already-released")
        self.assertEqual(len(self.posts), 1)

    def test_duplicate_run_on_a_stale_checkout_is_rejected_by_the_remote(self):
        self.commit("feat: ship")
        stale = self.root / "stale"
        subprocess.run(["git", "clone", "--quiet", str(self.root / "origin.git"), str(stale)], check=True,
                       stderr=subprocess.DEVNULL)
        self.publish()
        published = self.remote("rev-parse", "v0.1.0")
        os.chdir(stale)
        # The stale clone never fetched the new tag, so it computes the same version.
        # A later tagger date makes its annotated tag a different object.
        with patch.dict(os.environ, {"GIT_COMMITTER_DATE": "2099-01-01T00:00:00Z"}):
            with self.assertRaises(subprocess.CalledProcessError):
                release.run(release.git("rev-parse", "HEAD").strip(), "main", self.api)
        self.assertEqual(self.remote("rev-parse", "v0.1.0"), published)
        self.assertEqual(len(self.posts), 1)

    def test_interrupted_publication_recovers_after_newer_release(self):
        older = self.commit("feat: add feature")
        self.fail_post = lambda path: http_error(path, 503)
        with self.assertRaises(HTTPError):
            self.publish()
        self.assertEqual(self.remote("cat-file", "-t", "v0.1.0"), "tag")
        self.fail_post = None
        self.commit("fix: follow up")
        self.assertEqual(self.publish(), "Published v0.1.1.")
        self.assertEqual(self.posts[-1]["make_latest"], "true")
        self.assertEqual(self.publish(older), "Published v0.1.0.")
        self.assertEqual(self.posts[-1]["make_latest"], "false")
        self.assertEqual(self.posts[-1]["target_commitish"], older)

    def test_interrupted_publication_recovers_on_the_same_commit(self):
        self.commit("fix: ship")
        self.fail_post = lambda path: URLError("connection reset")
        with self.assertRaises(URLError):
            self.publish()
        self.fail_post = None
        self.assertEqual(self.outcome(), release.Outcome("released", "Published v0.0.1.", "v0.0.1"))
        self.assertEqual(self.posts[-1]["make_latest"], "true")

    def test_server_error_after_creation_is_reported_as_published(self):
        self.commit("fix: ship")
        self.fail_post = lambda path: http_error(path, 502)
        self.create_despite_failure = True
        self.assertEqual(self.outcome().result, "released")
        self.assertIn("v0.0.1", self.releases)

    def test_lost_response_after_creation_is_reported_as_published(self):
        for error in (URLError("response lost"), TimeoutError("read timed out")):
            with self.subTest(error=type(error).__name__):
                self.commit(f"fix: {type(error).__name__}")
                self.fail_post = lambda path, error=error: error
                self.create_despite_failure = True
                self.assertEqual(self.outcome().result, "released")

    def test_read_timeout_on_lookup_is_retried(self):
        self.commit("fix: ship")
        self.fail_get = lambda path: TimeoutError("read timed out")
        with self.assertRaises(TimeoutError):
            self.publish()
        self.assertEqual(self.gets, 3)
        self.assertFalse(self.posts)

    def test_concurrent_creation_returns_422(self):
        self.commit("fix: ship")
        self.fail_post = lambda path: http_error(path, 422)
        self.create_despite_failure = True
        self.assertEqual(self.outcome().result, "released")

    def test_422_without_a_release_is_an_error(self):
        self.commit("fix: ship")
        self.fail_post = lambda path: http_error(path, 422)
        with self.assertRaises(HTTPError):
            self.publish()

    def test_forbidden_is_not_retried(self):
        self.commit("fix: ship")
        self.fail_post = lambda path: http_error(path, 403)
        with self.assertRaises(HTTPError) as caught:
            self.publish()
        self.assertIn("contents: write", release.describe(caught.exception))
        self.assertFalse(self.waits)

    def test_published_lookup_failure_does_not_attempt_creation(self):
        self.commit("fix: ship")
        self.fail_get = lambda path: http_error(path, 503)
        with self.assertRaises(HTTPError):
            self.publish()
        self.assertFalse(self.posts)
        self.assertEqual(self.gets, 3)
        self.assertEqual(self.waits, [2, 4])
        self.fail_get = None
        self.assertEqual(self.publish(), "Published v0.0.1.")

    def test_network_outage_on_lookup_stops_after_retries(self):
        self.commit("fix: ship")
        self.fail_get = lambda path: URLError("network unreachable")
        with self.assertRaises(URLError):
            self.publish()
        self.assertEqual(self.gets, 3)
        self.assertFalse(self.posts)

    def test_lookup_permission_error_is_not_mistaken_for_missing_release(self):
        self.commit("fix: ship")
        self.fail_get = lambda path: http_error(path, 403)
        with self.assertRaises(HTTPError):
            self.publish()
        self.assertFalse(self.posts)
        self.assertEqual(self.gets, 1)

    def test_transient_lookup_failure_recovers_within_the_run(self):
        self.commit("fix: ship")
        failures = iter([http_error("/", 502), URLError("dns")])

        def flaky(path):
            error = next(failures, None)
            if error is None:
                self.fail_get = None
                raise http_error(path, 404)
            return error

        self.fail_get = flaky
        self.assertEqual(self.publish(), "Published v0.0.1.")

    def test_draft_is_preserved(self):
        self.commit("fix: ship")
        self.releases["v0.0.1"] = {"draft": True}
        with self.assertRaisesRegex(ValueError, "draft"):
            self.publish()
        self.assertFalse(self.posts)

    def test_prerelease_on_our_tag_is_preserved(self):
        self.commit("fix: ship")
        self.fail_post = lambda path: http_error(path, 503)
        with self.assertRaises(HTTPError):
            self.publish()
        self.fail_post = None
        self.releases["v0.0.1"] = {"prerelease": True}
        with self.assertRaisesRegex(ValueError, "prerelease"):
            self.publish()
        self.assertFalse(self.posts)

    def test_manual_tags_are_left_alone(self):
        for kind in ("lightweight", "annotated"):
            with self.subTest(kind=kind):
                self.commit(f"feat: {kind}")
                tag = "v0.9.0" if kind == "lightweight" else "v0.9.1"
                args = ["tag", tag] if kind == "lightweight" else ["tag", "-a", tag, "-m", "manual"]
                release.git(*args)
                release.git("push", "--quiet", "origin", tag)
                self.assertEqual(self.outcome().result, "manual-tag")
        self.assertFalse(self.posts)

    def test_delayed_older_run(self):
        older = self.commit("feat: first")
        self.commit("feat: second")
        self.publish()
        self.assertEqual(self.outcome(older), release.Outcome(
            "superseded", "Skipped a run superseded by v0.1.0.", "v0.1.0"))
        self.assertEqual(len(self.posts), 1)

    def test_unrelated_branch_and_global_tag_collision(self):
        release.git("switch", "--quiet", "-c", "experiment")
        other = self.commit("feat: experiment", branch="experiment")
        release.git("tag", "v0.1.0")
        release.git("push", "--quiet", "origin", "v0.1.0")
        self.assertIn("no longer on the default branch", self.publish())
        release.git("switch", "--quiet", "main")
        self.commit("feat: production")
        with self.assertRaisesRegex(ValueError, "already exists outside"):
            self.publish()
        self.assertEqual(self.remote("rev-parse", "v0.1.0"), other)
        self.assertFalse(self.posts)

    def test_existing_remote_tag_on_another_sha_is_never_moved(self):
        self.commit("fix: one")
        other = self.root / "other"
        subprocess.run(["git", "clone", "--quiet", str(self.root / "origin.git"), str(other)], check=True,
                       stderr=subprocess.DEVNULL)
        here = Path.cwd()
        os.chdir(other)
        release.git("config", "user.email", "maintainer@example.test")
        release.git("config", "user.name", "Maintainer")
        release.git("commit", "--allow-empty", "--quiet", "-m", "chore: elsewhere")
        release.git("tag", "v0.0.1")
        release.git("push", "--quiet", "origin", "v0.0.1")
        foreign = release.git("rev-parse", "HEAD").strip()
        os.chdir(here)
        # The run's clone predates the foreign tag, exactly like a slow checkout.
        sha = release.git("rev-parse", "HEAD").strip()
        with self.assertRaises(subprocess.CalledProcessError):
            release.run(sha, "main", self.api)
        self.assertEqual(self.remote("rev-parse", "v0.0.1"), foreign)
        self.assertFalse(self.posts)

    def test_wrong_checkout(self):
        self.commit("fix: code")
        with self.assertRaisesRegex(ValueError, "tested commit"):
            release.run(self.base, "main", self.api)
        self.assertFalse(self.posts)

    def test_dry_run_never_writes(self):
        self.commit("feat: preview")
        self.assertEqual(self.outcome(dry_run=True), release.Outcome("dry-run", "Would publish v0.1.0.", "v0.1.0"))
        self.assertEqual(release.git("tag", "--list").strip(), "")
        self.assertEqual(self.remote("tag", "--list"), "")
        self.assertFalse(self.posts)
        self.assertEqual(self.gets, 0)

    def test_dry_run_on_a_reserved_tag_does_not_complete_it(self):
        self.commit("fix: ship")
        self.fail_post = lambda path: http_error(path, 503)
        with self.assertRaises(HTTPError):
            self.publish()
        self.fail_post = None
        self.assertEqual(self.outcome(dry_run=True).message, "Would make sure v0.0.1 is published.")
        self.assertFalse(self.posts)


class Entrypoint(GitCase):
    def environ(self, **extra):
        env = {
            "GITHUB_API_URL": "https://api.example.test",
            "GITHUB_REPOSITORY": "owner/project",
            "GITHUB_SHA": release.git("rev-parse", "HEAD").strip(),
            "RELEASE_BRANCH": "main",
            "GH_TOKEN": "test-token",
            "GITHUB_OUTPUT": str(self.root / "output"),
            "GITHUB_STEP_SUMMARY": str(self.root / "summary"),
        }
        env.update(extra)
        return env

    def test_outputs_and_summary(self):
        self.commit("feat: ship")
        with patch.object(release, "Releases", return_value=self.api):
            self.assertIsNone(release.main(self.environ()))
        self.assertEqual((self.root / "output").read_text(),
                         "result=released\ntag=v0.1.0\nmessage=Published v0.1.0.\n")
        self.assertIn("Published v0.1.0.", (self.root / "summary").read_text())

    def test_failures_exit_with_a_readable_message(self):
        self.commit("fix: ship")
        self.fail_get = lambda path: http_error("https://api.example.test/x", 403)
        with patch.object(release, "Releases", return_value=self.api):
            error = release.main(self.environ())
        self.assertIn("HTTP 403", error)
        self.assertIn("contents: write", error)
        self.assertFalse((self.root / "output").exists())

    def test_timeouts_are_reported_without_a_traceback(self):
        self.commit("fix: ship")
        self.fail_get = lambda path: TimeoutError("read timed out")
        with patch.object(release, "Releases", return_value=self.api):
            self.assertEqual(release.main(self.environ()), "Release failed: read timed out")

    def test_validation_errors_are_reported(self):
        self.commit("fix: ship")
        with patch.object(release, "Releases", return_value=self.api):
            error = release.main(self.environ(GITHUB_SHA=self.base))
        self.assertEqual(error, "Release failed: The checkout does not match the tested commit.")

    def test_outputs_are_optional(self):
        self.commit("docs: only")
        env = self.environ()
        del env["GITHUB_OUTPUT"]
        with patch.object(release, "Releases", return_value=self.api):
            self.assertIsNone(release.main(env))
            del env["GITHUB_STEP_SUMMARY"]
            self.assertIsNone(release.main(env))
        self.assertIn("No releasable commits.", (self.root / "summary").read_text())

    def test_dry_run_flag(self):
        self.commit("fix: ship")
        with patch.object(release, "Releases", return_value=self.api):
            release.main(self.environ(RELEASE_DRY_RUN="true"))
        self.assertIn("result=dry-run", (self.root / "output").read_text())
        self.assertFalse(self.posts)


class Helpers(unittest.TestCase):
    def test_git_failures_other_than_not_ancestor_raise(self):
        with tempfile.TemporaryDirectory() as empty:
            here = Path.cwd()
            os.chdir(empty)
            self.addCleanup(os.chdir, here)
            with self.assertRaises(subprocess.CalledProcessError):
                release.ancestor("HEAD", "HEAD")


    def test_describe_server_errors_without_permission_hint(self):
        message = release.describe(http_error("https://api.example.test/releases", 500))
        self.assertEqual(message, "GitHub API returned HTTP 500 for https://api.example.test/releases.")


class RealRequest(unittest.TestCase):
    def test_real_request_payload(self):
        with patch("scripts.release.urlopen") as send:
            send.return_value.__enter__.return_value.read.return_value = b'{"ok":true}'
            result = release.Releases("https://api.example.test", "abc").request("/releases", {"name": "v1"})
            request = send.call_args.args[0]
            self.assertEqual(result, {"ok": True})
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.get_header("Authorization"), "Bearer abc")
            self.assertEqual(json.loads(request.data), {"name": "v1"})

    def test_lookup_is_a_get(self):
        with patch("scripts.release.urlopen") as send:
            send.return_value.__enter__.return_value.read.return_value = b'{"draft":false}'
            self.assertTrue(release.Releases("https://api.example.test", "abc").published("v1.0.0"))
            request = send.call_args.args[0]
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.full_url, "https://api.example.test/releases/tags/v1.0.0")


if __name__ == "__main__":
    unittest.main()
