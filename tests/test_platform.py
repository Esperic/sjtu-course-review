"""Portable course indices, real slide lifecycle and Windows installer safeguards."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import windows_setup as setup
from _common import CourseLayout, load_json
from _platform import local_file, safe_name
from audit_and_slice import discover_ppt_catalog
from cache import inspect_cache
from preprocess_course import Image


class PlatformTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / "测试 空格 #"
        self.home.mkdir()
        self.ly = CourseLayout(self.home)
        self.ly.ensure_dirs()

    def test_video_capture(self):
        from _common import find_ffmpeg
        from align_and_capture import grab_frame
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            self.skipTest("FFmpeg unavailable")
        video, frame = self.home / "录像 示例.mp4", self.home / "板书 #1.jpg"
        subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=320x240:rate=5", "-t", "1", "-c:v", "mpeg4", str(video)],
                       check=True, timeout=20)
        self.assertTrue(grab_frame(ffmpeg, str(video), 0.4, frame))
        with Image.open(frame) as img:
            self.assertEqual(img.size, (320, 240))
            img.verify()

    def test_paths(self):
        self.assertEqual(safe_name("aux.txt"), "_aux.txt")
        self.assertEqual(safe_name("课堂:1?. "), "课堂_1_")
        self.assertEqual(local_file(self.home.as_uri()), self.home)
        idx = self.ly.weeks_index_path
        idx.write_text(json.dumps({"path": r"C:\old\_cache\frames\test.png"}), encoding="utf-8-sig")
        self.assertEqual(self.ly.load_index(idx, {})["path"], str(self.ly.frames_dir / "test.png"))
        self.assertTrue(load_json(idx))

    @unittest.skipUnless(Image and shutil.which("pdftoppm") and shutil.which("pdftotext"), "Poppler + Pillow")
    def test_slide_cache_roundtrip(self):
        pdf = self.ly.canvas_files / "第一课 #1.pdf"
        Image.new("RGB", (120, 80), "white").save(pdf)
        subprocess.run([sys.executable, str(ROOT / "bin/sjtu-review"), "preprocess",
                        "--course-dir", str(self.home)], check=True, capture_output=True,
                       env=dict(os.environ, SJTU_REVIEW_NO_UPDATE_CHECK="1"))
        folder = self.ly.ppt_sheets_dir
        page = next(folder.glob("*/_pages/page-*.png"))
        sheet = next(folder.glob("*/sheet_*.png"))
        extra = page.parent / "page-0000001.png"
        extra.write_bytes(b"keep")
        size = inspect_cache(self.ly)
        self.assertEqual(size, page.stat().st_size + sheet.stat().st_size)
        data = page.read_bytes()
        page.write_bytes(b"edited")
        self.assertEqual(inspect_cache(self.ly, True), 0)
        self.assertTrue(sheet.exists())
        page.write_bytes(data)
        self.assertEqual(inspect_cache(self.ly, True), size)
        self.assertFalse(page.exists())
        self.assertTrue(discover_ppt_catalog(self.ly))
        self.assertTrue(page.exists() and sheet.exists())
        self.assertEqual(extra.read_bytes(), b"keep")
        pdf.write_bytes(b"changed")
        self.assertEqual(inspect_cache(self.ly, True), 0)
        self.assertTrue(page.exists())

    def test_install_ownership_and_copy_refresh(self):
        state = dict(owned=[], agents={}, files={})
        src = self.home / "src"
        src.mkdir()
        (src / "SKILL.md").write_text("1")
        parent = setup.AGENTS[0]
        target = self.home / parent / "sjtu-course-review/SKILL.md"
        with patch.multiple(setup, HOME=self.home, USER=self.home, SKILL=src,
                            STATE=self.home / "state.json", BIN=self.home / "bin"), \
                patch.object(setup, "run", side_effect=OSError), patch.dict(os.environ):
            (self.home / "venv").mkdir()
            with self.assertRaises(RuntimeError):
                setup.owned(state, "venv")
            setup.register(state, parent)
            (src / "SKILL.md").write_text("2")
            setup.register(state, parent)
            self.assertEqual(target.read_text(), "2")
            target.write_text("my edits")
            with self.assertRaises(RuntimeError):
                setup.register(state, parent)
            setup.BIN.mkdir()
            launcher = setup.BIN / "sjtu-review.cmd"
            launcher.write_bytes(b"personal")
            with self.assertRaises(RuntimeError):
                setup.managed_file(state, launcher.name, b"replace")
            self.assertEqual(launcher.read_bytes(), b"personal")
            setup.STATE.write_text("{}")
            setup.uninstall(state)
            self.assertEqual(target.read_text(), "my edits")
            self.assertEqual(launcher.read_bytes(), b"personal")
            self.assertTrue((self.home / "venv").exists())

    @unittest.skipUnless(os.name == "nt", "Windows native integration")
    def test_windows_install_repair_uninstall(self):
        install = self.home / "私有 安装"
        env = dict(os.environ, USERPROFILE=str(self.home), HOME=str(self.home),
                   SJTU_COURSE_REVIEW_HOME=str(install), SJTU_REVIEW_NO_UPDATE_CHECK="1")
        def invoke(*args):
            result = subprocess.run(args, env=env, cwd=self.home, capture_output=True,
                                    encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout
        for shell in ("powershell.exe", "pwsh.exe"):
            if not shutil.which(shell):
                continue
            ps = [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
            script = ROOT / "scripts/install.ps1"
            invoke(*ps, script, "-Minimal", "-NoPath")
            invoke(*ps, script, "-Minimal", "-Repair")
            state = load_json(install / "install-state.json")
            self.assertFalse(state["path_added"])
            cmd = str(install / "bin/sjtu-review.cmd")
            self.assertIn("sjtu-review", invoke(cmd, "version"))
            self.assertIn("deps", json.loads(invoke(cmd, "preflight", "--offline", "--json")))
            prefs = install / "preferences.json"
            prefs.write_text("{}")
            invoke(*ps, ROOT / "scripts/uninstall.ps1")
            self.assertTrue(prefs.exists())
            self.assertFalse(Path(cmd).exists())
            self.assertFalse((self.home / setup.AGENTS[0] / "sjtu-course-review").exists())
            self.assertTrue((setup.SKILL / "SKILL.md").exists())
