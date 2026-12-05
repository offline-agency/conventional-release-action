"""Contract tests for action.yml and the guard step that runs before any checkout."""

import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent

try:
    import yaml
except ImportError:  # pragma: no cover - CI installs PyYAML; the action itself never needs it.
    yaml = None


@unittest.skipIf(yaml is None and not os.environ.get("REQUIRE_YAML"), "PyYAML is not installed")
class Manifest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.action = yaml.safe_load((ROOT / "action.yml").read_text())

    def test_single_root_manifest(self):
        manifests = [p for p in ROOT.rglob("action.y*ml") if ".git" not in p.parts]
        self.assertEqual(manifests, [ROOT / "action.yml"])

    def test_marketplace_metadata(self):
        self.assertEqual(self.action["name"], "Offline Agency Conventional Release")
        self.assertLessEqual(len(self.action["description"]), 125)
        self.assertEqual(self.action["author"], "Offline Agency")
        self.assertEqual(set(self.action["branding"]), {"icon", "color"})
        self.assertEqual(self.action["runs"]["using"], "composite")

    def test_third_party_actions_are_pinned_to_full_shas(self):
        for step in self.action["runs"]["steps"]:
            if "uses" in step:
                self.assertRegex(step["uses"], r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")

    def test_scripts_are_loaded_from_the_action_path(self):
        runs = [step["run"] for step in self.action["runs"]["steps"] if "run" in step]
        self.assertEqual(runs, ['bash "$GITHUB_ACTION_PATH/scripts/guard.sh"',
                                'python3 -I "$GITHUB_ACTION_PATH/scripts/release.py"'])
        for script in ("scripts/guard.sh", "scripts/release.py"):
            self.assertTrue((ROOT / script).is_file(), script)

    def test_checkout_is_full_reserved_and_pinned_to_the_tested_sha(self):
        checkout = next(step for step in self.action["runs"]["steps"] if "uses" in step)
        self.assertTrue(checkout["uses"].startswith("actions/checkout@"))
        self.assertEqual(checkout["with"]["ref"], "${{ github.sha }}")
        self.assertEqual(checkout["with"]["repository"], "${{ github.repository }}")
        self.assertEqual(checkout["with"]["fetch-depth"], 0)
        self.assertEqual(checkout["with"]["path"], ".conventional-release")
        self.assertEqual(checkout["if"], "steps.guard.outputs.proceed == 'true'")

    def test_every_write_step_is_guarded(self):
        steps = self.action["runs"]["steps"]
        self.assertEqual(steps[0]["id"], "guard")
        for step in steps[1:]:
            self.assertEqual(step["if"], "steps.guard.outputs.proceed == 'true'")

    def test_documented_outputs_exist(self):
        self.assertEqual(set(self.action["outputs"]), {"result", "tag", "message"})
        readme = (ROOT / "README.md").read_text()
        for name in [*self.action["inputs"], *self.action["outputs"]]:
            self.assertIn(f"`{name}`", readme)

    def test_examples_use_the_published_major_and_minimal_permissions(self):
        for example in [ROOT / "examples/release.yml"]:
            workflow = yaml.safe_load(example.read_text())
            self.assertEqual(workflow["permissions"], {"contents": "read"})
            job = workflow["jobs"]["release"]
            self.assertEqual(job["permissions"], {"contents": "write"})
            self.assertIn("needs", job)
            self.assertIn("concurrency", job)
            self.assertFalse(job["concurrency"]["cancel-in-progress"])
            self.assertEqual(job["steps"][-1]["uses"], "offline-agency/conventional-release-action@v1")


class Guard(unittest.TestCase):
    def guard(self, action_path=ROOT, **env):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            base = {"PATH": os.environ["PATH"], "GITHUB_OUTPUT": str(output),
                    "GITHUB_ACTION_PATH": str(action_path), "EVENT_NAME": "push",
                    "GIT_REF": "refs/heads/main", "DEFAULT_BRANCH": "main",
                    "EVENT_DELETED": "false", "RUNNER_OS_NAME": "Linux", "GITHUB_SHA": "abc"}
            base.update(env)
            done = subprocess.run(["bash", str(ROOT / "scripts/guard.sh")], env=base,
                                  capture_output=True, text=True)
            values = dict(line.split("=", 1) for line in output.read_text().splitlines()) \
                if output.exists() else {}
            return done.returncode, values, done.stdout

    def test_push_to_default_branch_proceeds(self):
        code, values, _ = self.guard()
        self.assertEqual((code, values["proceed"], values["result"]), (0, "true", "pending"))

    def test_non_default_branch_custom_default_and_tags_are_skipped(self):
        cases = [
            {"EVENT_NAME": "pull_request", "GIT_REF": "refs/pull/1/merge"},
            {"EVENT_NAME": "workflow_dispatch"},
            {"GIT_REF": "refs/tags/v1.0.0"},
            {"GIT_REF": "refs/heads/feature"},
            {"GIT_REF": "refs/heads/main", "DEFAULT_BRANCH": "trunk"},
            {"DEFAULT_BRANCH": ""},
            {"EVENT_DELETED": "true"},
        ]
        for env in cases:
            with self.subTest(env=env):
                code, values, _ = self.guard(**env)
                self.assertEqual((code, values["proceed"], values["result"]), (0, "false", "skipped"))

    def test_custom_default_branch_proceeds(self):
        code, values, _ = self.guard(GIT_REF="refs/heads/trunk", DEFAULT_BRANCH="trunk")
        self.assertEqual(values["proceed"], "true")

    def test_windows_is_rejected(self):
        code, values, out = self.guard(RUNNER_OS_NAME="Windows")
        self.assertEqual(code, 1)
        self.assertIn("Linux or macOS", out)
        self.assertEqual(values, {})

    def test_missing_bundle_fails_before_anything_else(self):
        with tempfile.TemporaryDirectory() as empty:
            code, values, out = self.guard(action_path=empty, EVENT_NAME="pull_request")
        self.assertEqual(code, 1)
        self.assertIn("missing scripts/release.py", out)

    def test_missing_tools_are_reported(self):
        with tempfile.TemporaryDirectory() as bin_dir:
            Path(bin_dir, "git").symlink_to(subprocess.check_output(["which", "git"], text=True).strip())
            bash = subprocess.check_output(["which", "bash"], text=True).strip()
            Path(bin_dir, "bash").symlink_to(bash)
            code, _, out = self.guard(PATH=bin_dir)
        self.assertEqual(code, 1)
        self.assertIn("needs python3", out)

    def test_old_python_is_rejected(self):
        with tempfile.TemporaryDirectory() as bin_dir:
            for tool in ("git", "bash"):
                Path(bin_dir, tool).symlink_to(subprocess.check_output(["which", tool], text=True).strip())
            fake = Path(bin_dir, "python3")
            fake.write_text("#!/bin/sh\nexit 1\n")
            fake.chmod(0o755)
            code, _, out = self.guard(PATH=bin_dir)
        self.assertEqual(code, 1)
        self.assertIn("Python 3.9", out)


class Distribution(unittest.TestCase):
    """The runner downloads the tracked tree, so every referenced file must be committed."""

    def test_referenced_scripts_are_tracked(self):
        try:
            tracked = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).split()
        except subprocess.CalledProcessError:  # pragma: no cover - outside a Git checkout
            self.skipTest("not a Git checkout")
        if not tracked:  # pragma: no cover - before the first commit
            self.skipTest("nothing is committed yet")
        manifest = (ROOT / "action.yml").read_text()
        for script in re.findall(r"\$GITHUB_ACTION_PATH/([\w./-]+)", manifest):
            self.assertIn(script, tracked)


if __name__ == "__main__":
    unittest.main()
