"""Exercise the real dispatcher and Git using only temporary local remotes."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = "https://github.com/Esperic/sjtu-course-review.git"


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = dict(os.environ, HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1",
                        GIT_CONFIG_GLOBAL=str(self.home / ".gitconfig"), GIT_ALLOW_PROTOCOL="file",
                        SJTU_COURSE_REVIEW_HOME=str(self.home / "state"), SJTU_REVIEW_NO_UPDATE_CHECK="0")
        self.src = self.home / "upstream"
        self.local = self.home / "installation with spaces"
        self.cli = self.home / "sjtu-review"
        self.src.mkdir()
        self.git(self.src, "init", "-b", "main")
        self.git(self.src, "config", "user.email", "test@example.org")
        self.git(self.src, "config", "user.name", "Test")
        scripts = Path("skills/sjtu-course-review/scripts")
        (self.src / scripts).mkdir(parents=True)
        (self.src / "bin").mkdir()
        for name in [Path("bin/sjtu-review"), scripts / "update.py", scripts / "_platform.py"]:
            shutil.copy(ROOT / name, self.src / name)
        check = self.src / scripts / "preflight.py"
        check.write_text("print('old')\n")
        self.git(self.src, "add", ".")
        self.git(self.src, "commit", "-m", "initial")
        self.git(self.src, "config", "--global", f"url.{self.src.as_uri()}.insteadOf", PUBLIC)
        self.git(self.home, "clone", "--depth=1", PUBLIC, str(self.local))
        if os.name == "nt":
            self.cli = self.local / "bin/sjtu-review"
        else:
            self.cli.symlink_to(self.local / "bin/sjtu-review")
        check.write_text("import sys\nassert sys.argv[1:] == ['--offline']\nprint('new dependency check')\n")
        self.git(self.src, "commit", "-am", "new dependencies")

    def git(self, cwd, *args):
        return subprocess.run(["git", *args], env=self.env, cwd=cwd, capture_output=True,
                              check=True, text=True).stdout.strip()

    def call(self, *args, ok=True):
        proc = subprocess.run([sys.executable, str(self.cli), *args], env=self.env, cwd=self.home,
                              capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(proc.returncode == 0, ok, proc.stderr)
        return proc

    def test_symlink_shallow_clone_and_updated_preflight(self):
        self.assertIn("new dependency check", self.call("update").stdout)
        self.assertEqual(self.git(self.local, "rev-parse", "HEAD"), self.git(self.src, "rev-parse", "HEAD"))
        self.assertIn("已是最新", self.call("update").stdout)
        next((self.home / "state/checks").iterdir()).write_text("0")
        self.assertEqual(self.call("version").stderr, "")

    def test_use_installation_even_with_git_environment(self):
        self.env["GIT_DIR"] = str(self.src / ".git")
        self.env["GIT_WORK_TREE"] = str(self.src)
        self.assertIn("new dependency check", self.call("update").stdout)

    def test_refuse_local_changes_and_divergence(self):
        note = self.local / "note"
        note.write_text("keep")
        self.assertIn("本地改动", self.call("update", ok=False).stderr)
        self.assertEqual(note.read_text(), "keep")
        self.git(self.local, "add", "note")
        self.git(self.local, "-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-m", "mine")
        before = self.git(self.local, "rev-parse", "HEAD")
        self.assertIn("独立提交", self.call("update", ok=False).stderr)
        self.assertEqual(self.git(self.local, "rev-parse", "HEAD"), before)
        self.git(self.local, "checkout", "-b", "work")
        self.assertIn("仅支持更新 main", self.call("update", ok=False).stderr)

    def test_weekly_read_only_offline_and_opt_out(self):
        refs = self.git(self.local, "show-ref")
        self.call("preflight", "--offline")
        self.call("update", "--help")
        self.env["SJTU_REVIEW_NO_UPDATE_CHECK"] = "1"
        self.call("version")
        self.assertFalse((self.home / "state/checks").exists())
        self.env["SJTU_REVIEW_NO_UPDATE_CHECK"] = "0"
        proc = self.call("version")
        self.assertIn("sjtu-review update", proc.stderr)
        self.assertNotIn("update", proc.stdout)
        cache = next((self.home / "state/checks").iterdir())
        self.assertAlmostEqual(int(cache.read_text()) - time.time(), 7 * 86400, delta=10)
        self.assertEqual(self.call("version").stderr, "")
        cache.write_text("0")
        self.assertIn("sjtu-review update", self.call("version").stderr)
        self.assertEqual(refs, self.git(self.local, "show-ref"))
        self.assertEqual(self.git(self.local, "status", "--porcelain"), "")

    def test_network_failure_is_silent(self):
        self.src.rename(self.home / "offline")
        self.assertEqual(self.call("version").stderr, "")
        cache = next((self.home / "state/checks").iterdir())
        self.assertAlmostEqual(int(cache.read_text()) - time.time(), 86400, delta=10)
        self.call("update", ok=False)
