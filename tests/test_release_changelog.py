import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GIT_CLIFF = shutil.which("git-cliff")


@unittest.skipUnless(GIT_CLIFF, "git-cliff is not installed")
class ReleaseChangelogTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repo = Path(self.directory.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.commit("feat: initial release")
        self.git("tag", "v1.0.0")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.repo, check=True, capture_output=True, text=True
        ).stdout

    def commit(self, message):
        self.git("commit", "--allow-empty", "-qm", message)

    def cliff(self, *args):
        return subprocess.run(
            [GIT_CLIFF, "--config", str(ROOT / "cliff.toml"), *args],
            cwd=self.repo, check=True, capture_output=True, text=True,
        ).stdout

    def test_groups_and_feature_bump(self):
        for message in (
            "feat(api): add endpoint",
            "fix: correct error",
            "ci: update workflow",
            "docs: update guide",
            "refactor: simplify code",
            "test: cover behavior",
            "chore: tidy files",
            "chore(release): prepare for v1.0.0",
        ):
            self.commit(message)
        releases = json.loads(self.cliff("--bump", "--context"))
        self.assertEqual(releases[0]["version"], "v1.1.0")
        groups = [commit["group"] for commit in releases[0]["commits"]]
        self.assertCountEqual(
            groups,
            ["Features", "Bug Fixes", "CI/CD", "Documentation",
             "Refactoring & Tests", "Refactoring & Tests", "Miscellaneous"],
        )
        notes = self.cliff("--unreleased", "--bump", "--strip", "header")
        self.assertIn("## v1.1.0", notes)
        self.assertNotIn("prepare for", notes)
        self.assertNotIn("initial release", notes)

    def test_patch_and_breaking_bumps(self):
        self.commit("ci: update workflow")
        self.assertEqual(json.loads(self.cliff("--bump", "--context"))[0]["version"], "v1.0.1")
        self.commit("fix!: change public behavior")
        self.assertEqual(json.loads(self.cliff("--bump", "--context"))[0]["version"], "v2.0.0")

    def test_release_commit_alone_does_not_bump(self):
        self.commit("chore(release): prepare for v1.0.0")
        releases = json.loads(self.cliff("--bump", "--context"))
        self.assertEqual(releases[0]["version"], "v1.0.0")
        self.assertNotIn("prepare for", self.cliff("--bump"))


if __name__ == "__main__":
    unittest.main()
