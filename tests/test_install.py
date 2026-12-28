"""Installer tests use a private HOME and fake system installers, never sudo."""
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
sys.path.insert(0, str(ROOT / "skills/sjtu-course-review/scripts"))
import preflight


class InstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        if os.name == "nt":
            if self._testMethodName not in ("test_tex_inventory", "test_miktex_inventory", "test_real_compiler",
                                             "test_list_continues_after_display_math"):
                self.skipTest("Bash installer fixture")
            return
        self.tools = self.home / "tools"
        self.tools.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), PATH=str(self.tools) + os.pathsep + os.environ["PATH"],
                        SJTU_COURSE_REVIEW_HOME=str(self.home / "review"), PIP_NO_INDEX="1",
                        PYTHONDONTWRITEBYTECODE="1", SJTU_REVIEW_NO_UPDATE_CHECK="1")
        for name in ("ffmpeg", "pdftoppm", "pdftotext", "pdfimages", "sjtu-canvas"):
            self.stub(name, "exit 0")
        self.stub("uname", 'echo "${TEST_OS:-Linux}"')
        self.stub("sudo", 'echo "$*" >> "$HOME/log"; exit 1')
        self.stub("apt-get", 'echo "$*" >> "$HOME/log"; exit 1')
        self.stub("brew", 'echo "$*" >> "$HOME/log"; exit 1')
        self.stub("tlmgr", 'echo "$*" >> "$HOME/log"; exit 1')
        self.stub("curl", "exit 1")
        self.stub("xelatex", 'echo "! missing test package"; exit 1')

    def stub(self, name, command):
        path = self.tools / name
        path.write_text("#!/bin/bash\n" + command + "\n")
        path.chmod(0o755)

    def install(self, *args):
        proc = subprocess.run(["bash", "scripts/install.sh", "--local", *args], env=self.env,
                              cwd=ROOT, text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=40)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue((self.home / ".local/bin/sjtu-review").is_file())
        return proc.stdout

    def test_no_sudo_fallback(self):
        out = self.install("--no-sudo")
        self.assertIn("PDF test       : FAILED", out)
        self.assertIn("Keep Markdown", out)
        self.assertFalse((self.home / "log").exists())

    def test_install_retry_and_no_tex_mode(self):
        self.assertNotIn("PDF test", self.install("--minimal"))
        self.assertNotIn("PDF test", self.install("--no-pdf", "--no-canvas"))
        self.assertFalse((self.home / "log").exists())
        self.assertIn("Keep Markdown", self.install())
        self.assertIn("update", (self.home / "log").read_text())

    def test_missing_tex_repair(self):
        self.stub("sudo", 'if [[ "$1" == -n ]]; then shift; fi; exec "$@"')
        self.stub("apt-get", 'echo "$*" >> "$HOME/log"')
        self.install("--with-python-deps", "--with-canvas")
        log = (self.home / "log").read_text()
        for name in ["texlive-xetex", "texlive-latex-extra", "texlive-lang-chinese", "fonts-noto-cjk"]:
            self.assertIn(name, log)

    def test_mac_reuses_tex_distribution(self):
        self.env["TEST_OS"] = "Darwin"
        self.install()
        log = (self.home / "log").read_text()
        self.assertIn("collection-langchinese", log)
        self.assertNotIn("mactex-no-gui", log)

    def test_private_python_launcher(self):
        # Emulate a missing Pillow import in the host, with a ready private interpreter.
        self.stub("python3", 'if [[ "$2" == "from PIL"* ]]; then exit 1; fi\nexec "$REAL_PYTHON" "$@"')
        self.env["REAL_PYTHON"] = sys.executable
        py = self.home / "review/venv/bin/python"
        py.parent.mkdir(parents=True)
        py.write_text('#!/bin/bash\nif [[ "$1" == -m && "$2" == pip ]]; then exit 0; fi\n'
                      'echo used >> "$HOME/venv-log"\nexec "$REAL_PYTHON" "$@"\n')
        py.chmod(0o755)
        self.install("--no-pdf")
        (self.home / "venv-log").write_text("")
        cli = self.home / ".local/bin/sjtu-review"
        subprocess.run([str(cli), "version"], env=self.env, capture_output=True, check=True)
        self.assertIn("used", (self.home / "venv-log").read_text())

    def test_unrelated_preflight_failure_does_not_install_tex(self):
        self.env["REAL_PYTHON"] = sys.executable
        self.stub("python3", 'if [[ "$2" == preflight ]]; then exit 9; fi\nexec "$REAL_PYTHON" "$@"')
        proc = subprocess.run(["bash", "scripts/install.sh", "--local"], env=self.env,
                              cwd=ROOT, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 9)
        self.assertFalse((self.home / "log").exists())

    def test_pdf_failure_json(self):
        proc = subprocess.run([sys.executable, str(ROOT / "bin/sjtu-review"), "preflight", "--offline",
                              "--test-pdf", "--json"], env=self.env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        deps = json.loads(proc.stdout)["deps"]
        self.assertFalse(deps["pdf_ready"])
        self.assertIn("missing test package", deps["pdf_error"])

    def test_list_continues_after_display_math(self):
        from build_chapter_pdf import parse_markdown_to_latex
        md = "1. 定义\n   $$\n   x=1\n   $$\n   公式说明\n2. 类比\n3. 应用\n\n普通段落"
        body = parse_markdown_to_latex(md, str(self.home))[-1]
        self.assertEqual(body.count(r"\begin{enumerate}"), 1)
        self.assertEqual(body.count(r"\item "), 3)
        self.assertLess(body.index("应用"), body.index(r"\end{enumerate}"))
        self.assertLess(body.index(r"\end{enumerate}"), body.index("普通段落"))

    def test_miktex_inventory(self):
        tool = self.home / "miktex/bin/x64/kpsewhich.exe"
        package = self.home / "tex/latex/base/article.cls"
        package.parent.mkdir(parents=True)
        package.touch()
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(preflight.miktex_inventory(tool, {"article.cls", "missing.sty"}),
                             (["missing.sty"], False))

    def test_tex_inventory(self):
        result = subprocess.CompletedProcess([], 1, stdout="/tex/ctex.sty\n/tex/FandolSong-Regular.otf\n")
        with patch("preflight.shutil.which", return_value="kpsewhich"), \
             patch("build_chapter_pdf.detect_font_blocks", return_value=("", "")), \
             patch("preflight.subprocess.run", return_value=result):
            missing, fandol = preflight.tex_inventory()
        self.assertTrue(fandol)
        self.assertNotIn("ctex.sty", missing)
        self.assertIn("fvextra.sty", missing)
        self.assertIn("multicol.sty", missing)

    @unittest.skipUnless(shutil.which("xelatex") and shutil.which("kpsewhich"), "TeX not installed")
    def test_real_compiler(self):
        missing, _ = preflight.tex_inventory()
        if missing:
            self.skipTest("Incomplete TeX installation")
        self.assertIsNone(preflight.test_pdf_build())
