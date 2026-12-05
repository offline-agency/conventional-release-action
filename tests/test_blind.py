"""Black-box tests for the documented conventional release contract."""

import contextlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock
from urllib.error import HTTPError, URLError

from scripts import release


def http_error(status):
    return HTTPError("https://api.github.test/releases", status, "test error", None, None)


class GitRepo:
    """A real clone with a bare origin; no Git behavior is mocked."""

    def __enter__(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.origin = self.root / "origin.git"
        self.clone = self.root / "clone"
        self.command("init", "--bare", "--initial-branch=main", str(self.origin), cwd=self.root)
        self.command("clone", str(self.origin), str(self.clone), cwd=self.root)
        self.git("config", "user.name", "Blind Test")
        self.git("config", "user.email", "blind@example.test")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "tag.gpgsign", "false")
        self.git("checkout", "-b", "main")
        self.number = 0
        self.commit("chore: initial commit")
        return self

    def __exit__(self, exc_type, exc, tb):
        self.temp.cleanup()

    @staticmethod
    def command(*args, cwd):
        return subprocess.run(
            ["git", *args], cwd=cwd, check=True, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ).stdout.strip()

    def git(self, *args):
        return self.command(*args, cwd=self.clone)

    def remote_git(self, *args):
        return self.command(*args, cwd=self.origin)

    @property
    def head(self):
        return self.git("rev-parse", "HEAD")

    def commit(self, message):
        self.number += 1
        (self.clone / "change.txt").write_text(str(self.number), encoding="utf-8")
        self.git("add", "change.txt")
        self.git("commit", "-m", message)
        self.git("push", "-u", "origin", "main")
        return self.head

    def tag(self, name, annotated=False):
        if annotated:
            self.git("tag", "-a", name, "-m", "maintainer's version tag")
        else:
            self.git("tag", name)
        self.git("push", "origin", f"refs/tags/{name}")

    def checkout(self, sha):
        self.git("checkout", "--detach", sha)

    def run(self, releases, dry_run=False, sha=None):
        self.git("fetch", "--tags", "origin")
        with in_directory(self.clone):
            return release.run(sha or self.head, "main", releases, dry_run=dry_run)

    def remote_tag_sha(self, name):
        return self.remote_git("rev-parse", f"refs/tags/{name}^{{}}")


@contextlib.contextmanager
def in_directory(path):
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


class FakeReleases:
    def __init__(self):
        self.published_tags = set()
        self.ensure_calls = []
        self.fail_next = False

    def published(self, tag):
        return tag in self.published_tags

    def ensure(self, tag, sha, latest):
        self.ensure_calls.append((tag, sha, latest))
        if self.fail_next:
            self.fail_next = False
            raise URLError("simulated interruption after tag push")
        if tag in self.published_tags:
            return release.Outcome("already-released", "already published", tag)
        self.published_tags.add(tag)
        return release.Outcome("released", "published", tag)


class VersionPolicyTests(unittest.TestCase):
    def assert_version(self, message, baseline, expected, annotated=False):
        with GitRepo() as repo:
            if baseline:
                repo.tag(baseline, annotated=annotated)
            sha = repo.commit(message)
            outcome = repo.run(FakeReleases())
            self.assertEqual((outcome.result, outcome.tag), ("released", expected))
            self.assertEqual(repo.remote_tag_sha(expected), sha)

    def test_first_release_starts_at_zero_zero_zero(self):
        self.assert_version("feat: first feature", None, "v0.1.0")

    def test_breaking_header_before_one_zero_bumps_minor(self):
        self.assert_version("feat(api)!: change response", "v0.2.3", "v0.3.0")

    def test_breaking_footer_before_one_zero_bumps_minor(self):
        self.assert_version(
            "fix(api): change response\n\nBREAKING CHANGE: clients must migrate",
            "v0.2.3", "v0.3.0",
        )

    def test_breaking_header_after_one_zero_bumps_major(self):
        self.assert_version("fix(api)!: change response", "v1.2.3", "v2.0.0")

    def test_multiline_breaking_footers_bump_major(self):
        for marker in ("BREAKING CHANGE", "BREAKING-CHANGE"):
            with self.subTest(marker=marker):
                message = (
                    "fix(parser): accept input\n\n"
                    "An ordinary multiline body.\n\n"
                    f"{marker}: callers must pass a new argument\n"
                    "Migration details continue on this line."
                )
                self.assert_version(message, "v1.2.3", "v2.0.0")

    def test_breaking_marker_only_counts_at_start_of_line(self):
        self.assert_version(
            "fix(parser): correct input\n\nThe text mentions BREAKING CHANGE: in prose.",
            "v1.2.3", "v1.2.4",
        )

    def test_scoped_feature_bumps_minor(self):
        self.assert_version("feat(parser): accept arrays", "v1.2.3", "v1.3.0")

    def test_fix_perf_refactor_and_revert_bump_patch(self):
        for kind in ("fix", "perf", "refactor", "revert"):
            with self.subTest(kind=kind):
                self.assert_version(f"{kind}(parser): adjust parsing", "v1.2.3", "v1.2.4")

    def test_docs_only_and_other_non_releasable_commits_do_not_release(self):
        with GitRepo() as repo:
            repo.tag("v1.2.3")
            for message in (
                "docs: update guide", "test: cover guide", "ci: tune workflow",
                "chore: tidy files", "style: format", "build: update build",
                "Feat: uppercase type is not conventional", "plain subject",
            ):
                repo.commit(message)
            outcome = repo.run(FakeReleases())
            self.assertEqual(outcome.result, "no-release")
            self.assertEqual(repo.git("tag", "--list"), "v1.2.3")

    def test_commit_body_does_not_override_non_releasable_subject(self):
        with GitRepo() as repo:
            repo.tag("v1.2.3")
            repo.commit("docs: update guide\n\nfeat: this is only body text")
            self.assertEqual(repo.run(FakeReleases()).result, "no-release")

    def test_largest_bump_wins_for_mixed_commits(self):
        with GitRepo() as repo:
            repo.tag("v1.2.3")
            for message in (
                "docs: explain change", "fix: repair edge case",
                "feat(ui): add screen", "refactor(core)!: remove old API",
            ):
                repo.commit(message)
            self.assertEqual(repo.run(FakeReleases()).tag, "v2.0.0")

    def test_stable_tags_are_ordered_numerically(self):
        with GitRepo() as repo:
            repo.tag("v2.10.0")
            repo.commit("docs: checkpoint")
            repo.tag("v2.9.9")
            repo.commit("fix: correct typo")
            self.assertEqual(repo.run(FakeReleases()).tag, "v2.10.1")

    def test_prerelease_floating_and_malformed_tags_are_ignored(self):
        with GitRepo() as repo:
            repo.tag("v1.2.3")
            repo.commit("docs: checkpoint")
            for name in ("v9.0.0-rc.1", "v1", "v01.2.3", "2.0.0"):
                repo.tag(name)
            repo.commit("fix: correct typo")
            self.assertEqual(repo.run(FakeReleases()).tag, "v1.2.4")

    def test_annotated_and_lightweight_tags_are_baselines(self):
        for annotated in (False, True):
            with self.subTest(annotated=annotated):
                self.assert_version("fix: correct typo", "v1.2.3", "v1.2.4", annotated)

    def test_manual_one_zero_promotion_is_left_alone_then_breaking_is_major(self):
        with GitRepo() as repo:
            repo.tag("v1.0.0", annotated=True)
            existing = repo.head
            manual = repo.run(FakeReleases())
            self.assertEqual((manual.result, manual.tag), ("manual-tag", "v1.0.0"))
            self.assertEqual(repo.remote_tag_sha("v1.0.0"), existing)
            repo.commit("feat(api)!: change protocol")
            self.assertEqual(repo.run(FakeReleases()).tag, "v2.0.0")


class PublicationTests(unittest.TestCase):
    def test_release_pushes_annotated_tag_at_exact_tested_sha(self):
        with GitRepo() as repo:
            sha = repo.commit("feat: add feature")
            releases = FakeReleases()
            outcome = repo.run(releases)
            self.assertEqual((outcome.result, outcome.tag), ("released", "v0.1.0"))
            self.assertEqual(repo.remote_git("cat-file", "-t", "refs/tags/v0.1.0"), "tag")
            self.assertEqual(repo.remote_tag_sha("v0.1.0"), sha)
            self.assertEqual(releases.ensure_calls, [("v0.1.0", sha, True)])

    def test_rerun_is_idempotent(self):
        with GitRepo() as repo:
            repo.commit("feat: add feature")
            releases = FakeReleases()
            self.assertEqual(repo.run(releases).result, "released")
            tag_sha = repo.remote_tag_sha("v0.1.0")
            self.assertEqual(repo.run(releases).result, "already-released")
            self.assertEqual(repo.remote_tag_sha("v0.1.0"), tag_sha)
            self.assertEqual(releases.published_tags, {"v0.1.0"})

    def test_interrupted_release_is_completed_on_retry(self):
        with GitRepo() as repo:
            sha = repo.commit("feat: add feature")
            releases = FakeReleases()
            releases.fail_next = True
            with self.assertRaises(URLError):
                repo.run(releases)
            self.assertEqual(repo.remote_tag_sha("v0.1.0"), sha)
            outcome = repo.run(releases)
            self.assertEqual((outcome.result, outcome.tag), ("released", "v0.1.0"))
            self.assertEqual(releases.published_tags, {"v0.1.0"})

    def test_repairing_older_release_after_newer_sets_latest_false(self):
        with GitRepo() as repo:
            repo.tag("v1.0.0")
            older_sha = repo.commit("feat: add feature")
            releases = FakeReleases()
            releases.fail_next = True
            with self.assertRaises(URLError):
                repo.run(releases)
            newer_sha = repo.commit("fix: repair feature")
            self.assertEqual(repo.run(releases).tag, "v1.1.1")
            repo.checkout(older_sha)
            repaired = repo.run(releases)
            self.assertEqual((repaired.result, repaired.tag), ("released", "v1.1.0"))
            self.assertIn(("v1.1.1", newer_sha, True), releases.ensure_calls)
            self.assertIn(("v1.1.0", older_sha, False), releases.ensure_calls)

    def test_older_unreleased_run_is_superseded(self):
        with GitRepo() as repo:
            repo.tag("v1.0.0")
            older_sha = repo.commit("feat: old feature")
            repo.commit("feat: new feature")
            releases = FakeReleases()
            self.assertEqual(repo.run(releases).result, "released")
            repo.checkout(older_sha)
            outcome = repo.run(releases)
            self.assertEqual(outcome.result, "superseded")
            self.assertEqual(repo.remote_tag_sha("v1.1.0"), repo.git("rev-parse", "origin/main"))

    def test_commit_not_on_default_branch_is_skipped(self):
        with GitRepo() as repo:
            repo.git("checkout", "-b", "side")
            (repo.clone / "side.txt").write_text("side", encoding="utf-8")
            repo.git("add", "side.txt")
            repo.git("commit", "-m", "feat: side feature")
            side_sha = repo.head
            outcome = repo.run(FakeReleases())
            self.assertEqual(outcome.result, "not-on-branch")
            self.assertEqual(repo.head, side_sha)
            self.assertEqual(repo.git("tag", "--list"), "")

    def test_foreign_tag_collision_never_moves_tag(self):
        with GitRepo() as repo:
            repo.git("checkout", "-b", "side")
            (repo.clone / "side.txt").write_text("side", encoding="utf-8")
            repo.git("add", "side.txt")
            repo.git("commit", "-m", "docs: side branch")
            foreign_sha = repo.head
            repo.tag("v0.1.0")
            repo.git("checkout", "main")
            repo.commit("feat: main feature")
            releases = FakeReleases()
            with self.assertRaises(ValueError):
                repo.run(releases)
            self.assertEqual(repo.remote_tag_sha("v0.1.0"), foreign_sha)
            self.assertEqual(releases.ensure_calls, [])

    def test_sha_must_match_checked_out_head(self):
        with GitRepo() as repo:
            previous = repo.head
            repo.commit("feat: add feature")
            with self.assertRaises(ValueError):
                repo.run(FakeReleases(), sha=previous)

    def test_dry_run_reports_version_without_writing(self):
        with GitRepo() as repo:
            repo.commit("feat: add feature")
            releases = FakeReleases()
            outcome = repo.run(releases, dry_run=True)
            self.assertEqual((outcome.result, outcome.tag), ("dry-run", "v0.1.0"))
            self.assertEqual(repo.git("tag", "--list"), "")
            self.assertEqual(repo.remote_git("tag", "--list"), "")
            self.assertEqual(releases.ensure_calls, [])


class ReleasesApiTests(unittest.TestCase):
    def make_releases(self, attempts=3, waits=None):
        if waits is None:
            waits = []
        return release.Releases("https://api.github.test/repos/o/r", "token", attempts=attempts,
                                wait=waits.append)

    def test_missing_release_404_allows_post_with_generated_notes_payload(self):
        client = self.make_releases()
        calls = []
        posted = False

        def request(path, payload=None):
            nonlocal posted
            calls.append((path, payload))
            if path == "/releases/tags/v1.2.3":
                if not posted:
                    raise http_error(404)
                return {"tag_name": "v1.2.3", "draft": False, "prerelease": False}
            posted = True
            return {"tag_name": "v1.2.3", "draft": False, "prerelease": False}

        with mock.patch.object(client, "request", side_effect=request):
            outcome = client.ensure("v1.2.3", "a" * 40, latest=True)
        self.assertEqual((outcome.result, outcome.tag), ("released", "v1.2.3"))
        posts = [payload for path, payload in calls if path == "/releases"]
        self.assertEqual(len(posts), 1)
        self.assertTrue({
            "tag_name", "name", "target_commitish", "generate_release_notes", "make_latest",
        }.issubset(posts[0]))
        self.assertEqual(posts[0]["tag_name"], "v1.2.3")
        self.assertIsInstance(posts[0]["name"], str)
        self.assertTrue(posts[0]["name"])
        self.assertEqual(posts[0]["target_commitish"], "a" * 40)
        self.assertIs(posts[0]["generate_release_notes"], True)
        self.assertEqual(posts[0]["make_latest"], "true")

    def test_existing_published_release_is_not_posted_again(self):
        client = self.make_releases()
        with mock.patch.object(client, "request", return_value={"draft": False, "prerelease": False}) as request:
            outcome = client.ensure("v1.2.3", "a" * 40, latest=True)
        self.assertEqual(outcome.result, "already-released")
        self.assertEqual(request.call_count, 1)
        self.assertEqual(request.call_args.args[0], "/releases/tags/v1.2.3")

    def test_draft_and_prerelease_are_preserved(self):
        for field in ("draft", "prerelease"):
            with self.subTest(field=field):
                client = self.make_releases()
                response = {"draft": False, "prerelease": False, field: True}
                with mock.patch.object(client, "request", return_value=response) as request:
                    with self.assertRaises(ValueError):
                        client.ensure("v1.2.3", "a" * 40, latest=True)
                self.assertEqual(request.call_count, 1)
                self.assertEqual(request.call_args.args[0], "/releases/tags/v1.2.3")

    def test_transient_lookup_errors_retry_then_post(self):
        for error in (URLError("timeout"), http_error(408), http_error(429), http_error(503)):
            with self.subTest(error=str(error)):
                waits = []
                client = self.make_releases(waits=waits)
                lookups = 0
                posted = False

                def request_response(path, payload=None):
                    nonlocal lookups, posted
                    if path == "/releases":
                        posted = True
                        return {"draft": False, "prerelease": False}
                    lookups += 1
                    if lookups == 1:
                        raise error
                    if not posted:
                        raise http_error(404)
                    return {"draft": False, "prerelease": False}

                with mock.patch.object(client, "request", side_effect=request_response) as request:
                    self.assertEqual(client.ensure("v1.2.3", "a" * 40, latest=True).result,
                                     "released")
                self.assertGreaterEqual(request.call_count, 3)
                self.assertEqual(request.call_args_list[0].args[0], "/releases/tags/v1.2.3")
                self.assertEqual(request.call_args_list[1].args[0], "/releases/tags/v1.2.3")
                self.assertIn("/releases", [call.args[0] for call in request.call_args_list])
                self.assertEqual(len(waits), 1)

    def test_exhausted_transient_lookup_never_posts(self):
        waits = []
        client = self.make_releases(attempts=3, waits=waits)
        calls = []

        def request(path, payload=None):
            calls.append((path, payload))
            raise http_error(503)

        with mock.patch.object(client, "request", side_effect=request):
            with self.assertRaises(HTTPError):
                client.ensure("v1.2.3", "a" * 40, latest=True)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(path == "/releases/tags/v1.2.3" and payload is None
                            for path, payload in calls))
        self.assertEqual(len(waits), 2)

    def test_non_transient_lookup_error_never_posts(self):
        client = self.make_releases()
        with mock.patch.object(client, "request", side_effect=http_error(403)) as request:
            with self.assertRaises(HTTPError):
                client.ensure("v1.2.3", "a" * 40, latest=True)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(request.call_args.args[0], "/releases/tags/v1.2.3")

    def test_post_error_is_rechecked_before_failure(self):
        client = self.make_releases()
        post_attempted = False

        def request_response(path, payload=None):
            nonlocal post_attempted
            if path == "/releases":
                post_attempted = True
                raise URLError("response lost")
            if not post_attempted:
                raise http_error(404)
            return {"draft": False, "prerelease": False}

        with mock.patch.object(client, "request", side_effect=request_response) as request:
            outcome = client.ensure("v1.2.3", "a" * 40, latest=False)
        self.assertIn(outcome.result, ("released", "already-released"))
        calls = request.call_args_list
        paths = [call.args[0] for call in calls]
        self.assertIn("/releases", paths)
        self.assertEqual(paths[0], "/releases/tags/v1.2.3")
        self.assertIn("/releases/tags/v1.2.3", paths[paths.index("/releases") + 1:])
        for call in calls:
            if call.args[0] == "/releases":
                payload = call.args[1] if len(call.args) > 1 else call.kwargs["payload"]
                self.assertEqual(payload["make_latest"], "false")


class MainTests(unittest.TestCase):
    def environment(self, root, dry_run=False):
        environment = {
            "GITHUB_API_URL": "https://api.github.test",
            "GITHUB_REPOSITORY": "owner/repository",
            "GITHUB_SHA": "a" * 40,
            "RELEASE_BRANCH": "main",
            "GH_TOKEN": "test-token",
            "GITHUB_OUTPUT": str(root / "output"),
            "GITHUB_STEP_SUMMARY": str(root / "summary"),
        }
        if dry_run:
            environment["RELEASE_DRY_RUN"] = "true"
        return environment

    def test_main_writes_result_tag_message_and_summary(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            environment = self.environment(root, dry_run=True)
            outcome = release.Outcome("dry-run", "Would publish v0.1.0", "v0.1.0")
            with mock.patch.object(release, "run", return_value=outcome) as run:
                self.assertIsNone(release.main(environment))
            self.assertTrue(run.called)
            dry_run_argument = (run.call_args.kwargs["dry_run"] if "dry_run" in run.call_args.kwargs
                                else run.call_args.args[3])
            self.assertTrue(dry_run_argument)
            lines = (root / "output").read_text(encoding="utf-8").splitlines()
            self.assertEqual(dict(line.split("=", 1) for line in lines), {
                "result": "dry-run", "tag": "v0.1.0", "message": "Would publish v0.1.0",
            })
            self.assertIn("Would publish v0.1.0", (root / "summary").read_text(encoding="utf-8"))

    def test_main_returns_prefixed_error_on_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            environment = self.environment(Path(temp))
            with mock.patch.object(release, "run", side_effect=ValueError("foreign tag")):
                error = release.main(environment)
            self.assertIsInstance(error, str)
            self.assertTrue(error.startswith("Release failed:"))


if __name__ == "__main__":
    unittest.main()
