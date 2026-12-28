#!/usr/bin/env python3
"""Step 0 Preflight Doctor for sjtu-course-review.
Checks sjtu-canvas CLI, login/classroom status, local PDF/image/ffmpeg/XeLaTeX dependencies,
global preferences, and scans existing courses in the workspace. Zero LLM tokens."""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _platform import windows_fonts
from _common import (  # noqa: E402
    CourseLayout,
    GLOBAL_PREFS_PATH,
    find_ffmpeg,
    find_sjtu_canvas_cmd,
    load_global_prefs,
    load_json,
    run_sjtu_canvas,
    save_global_prefs,
)


def check_cjk_fonts() -> list[str]:
    fc = shutil.which("fc-list")
    if not fc:
        return sorted(windows_fonts())
    try:
        out = subprocess.check_output([fc, ":lang=zh", "family"], encoding="utf-8", errors="replace", timeout=10)
    except Exception:
        return sorted(windows_fonts())
    found = windows_fonts()
    for line in out.splitlines():
        for fam in line.split(","):
            f = fam.strip()
            if f:
                found.add(f)
    preferred = [
        "Noto Serif CJK SC",
        "Noto Sans CJK SC",
        "Noto Sans Mono CJK SC",
        "AR PL KaitiM GB",
        "Source Han Serif SC",
        "Songti SC",
        "PingFang SC",
        "SimSun", "Microsoft YaHei", "FandolSong",
    ]
    return [f for f in preferred if f in found]


def miktex_inventory(executable, required):
    """Read installed files without asking MiKTeX to download optional fonts."""
    roots = [p.parent for p in Path(executable).parents if p.name.lower() == "miktex"
             and (p.parent / "tex").is_dir()]
    roots.extend(Path(os.environ[key]) / "MiKTeX" for key in ("APPDATA", "LOCALAPPDATA", "PROGRAMDATA")
                 if os.getenv(key))
    missing = set(required)
    fandol = False
    for root in roots:
        for _, _, files in os.walk(root / "tex"):
            missing.difference_update(files)
            if not missing:
                break
        if not fandol:
            fandol = any("FandolSong-Regular.otf" in files
                         for _, _, files in os.walk(root / "fonts/opentype"))
    return sorted(missing), fandol


def tex_inventory() -> tuple[list[str] | None, bool]:
    """Use the real template (including the extra cheat-sheet packages)."""
    lookup = shutil.which("kpsewhich")
    if not lookup:
        return None, False
    from build_chapter_pdf import build_preamble
    preamble = build_preamble("PDF", cheatsheet=True)
    packages = re.findall(r"\\usepackage(?:\[[^\]]*\])?\{([^}]+)\}", preamble)
    required = {p.strip() + ".sty" for group in packages for p in group.split(",")}
    required.add("article.cls")
    if os.name == "nt" and "miktex" in lookup.lower():
        return miktex_inventory(lookup, required)
    try:
        proc = subprocess.run(["kpsewhich", *sorted(required), "FandolSong-Regular.otf"],
                              capture_output=True, encoding="utf-8", errors="replace", timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None, False
    found = {Path(p).name for p in proc.stdout.splitlines()}
    return sorted(required - found), "FandolSong-Regular.otf" in found


def test_pdf_build() -> str | None:
    """Run the actual chapter compiler, using only disposable files."""
    with tempfile.TemporaryDirectory(prefix="sjtu_pdf_test_") as tmp:
        folder = Path(tmp)
        md = folder / "测试 讲义.md"
        md.write_text(r"""# 课程复习测试

## 公式与表格

$$\int_0^1 x^2\,dx=\frac{1}{3}$$

| 项目 | 结果 |
| --- | --- |
| 中文测试 | 通过 |

1. 第一项
   $$x^2=1$$
   公式说明
2. 第二项

> [!TIP]
> 提示与公式 $a+b$。

```mermaid
flowchart LR
A["输入"] --> B["输出"]
```

![示意图](样图 #1.png)
""", encoding="utf-8")
        # Tiny two-colour RGB strip. PDF compilation itself does not require Pillow.
        (folder / "样图 #1.png").write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAACAAAAACCAIAAAC2fEmeAAAAFElEQVR4nGOQ866iKWIwTeyiKQIA3nxAYde24V8AAAAASUVORK5CYII="))
        compiler = Path(__file__).with_name("build_chapter_pdf.py").resolve()
        try:
            pdf = md.with_suffix(".pdf")
            for extra in ([], ["--cheatsheet", "--cols", "2"]):
                pdf.unlink(missing_ok=True)
                proc = subprocess.run([sys.executable, "-B", str(compiler), str(md), *extra],
                                  cwd=tmp, env=dict(os.environ, TMPDIR=tmp),
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  encoding="utf-8", errors="replace", timeout=900 if os.name == "nt" or os.getenv("SJTU_REVIEW_TEX_SETUP") else 120)
                if proc.returncode:
                    lines = proc.stdout.splitlines()
                    return next((s for s in lines if s.startswith("!")), " ".join(lines[-12:]))[-900:] or "XeLaTeX failed"
                if not pdf.exists() or not pdf.read_bytes().startswith(b"%PDF-"):
                    return "No valid PDF generated"
                if shutil.which("pdftotext"):
                    text = subprocess.check_output(["pdftotext", "-enc", "UTF-8", str(pdf), "-"], timeout=15,
                                                   stderr=subprocess.STDOUT).decode("utf-8", "replace")
                    if "中文测试" not in "".join(text.split()):
                        return "PDF Chinese table text could not be read back"
                if shutil.which("pdfimages"):
                    listing = subprocess.check_output(["pdfimages", "-list", str(pdf)], timeout=15,
                                                      stderr=subprocess.STDOUT)
                    if not re.search(rb"^\s*\d+\s+\d+\s+image\s", listing, re.M):
                        return "PDF does not contain the test image"
                if shutil.which("pdftoppm"):
                    subprocess.run(["pdftoppm", "-singlefile", "-png", "-r", "72", str(pdf),
                                    str(folder / "preview")], check=True, capture_output=True, timeout=30)
                    if not (folder / "preview.png").is_file():
                        return "PDF preview failed"
        except (OSError, subprocess.SubprocessError) as exc:
            return str(exc)
    return None


def scan_existing_courses(workspace_root: Path) -> list[dict]:
    results = []
    if not workspace_root.exists():
        return results
    for sub in sorted(workspace_root.iterdir()):
        if not sub.is_dir() or sub.name.startswith("."):
            continue
        ly = CourseLayout(sub)
        if not (ly.config_path.exists() or ly.raw_transcripts.exists() or ly.dashboard.exists()):
            continue
        cfg = load_json(ly.config_path, {}) or {}
        raw_n = len(list(ly.raw_transcripts.glob("*.txt"))) if ly.raw_transcripts.exists() else 0
        note_n = len(list(ly.period_notes_dir.glob("*_p*_lossless.md"))) if ly.period_notes_dir.exists() else 0
        ch_md = len(list(ly.chapters_dir.glob("Ch*.md"))) if ly.chapters_dir.exists() else 0
        ch_pdf = len(list(ly.chapters_dir.glob("Ch*.pdf"))) if ly.chapters_dir.exists() else 0
        results.append({
            "dir": str(sub),
            "name": cfg.get("course_name") or sub.name,
            "code": cfg.get("course_code") or "",
            "layout": "legacy" if ly.is_legacy else "clean",
            "raw_videos": raw_n,
            "period_notes": note_n,
            "chapters_md": ch_md,
            "chapters_pdf": ch_pdf,
            "has_dashboard": ly.dashboard.exists(),
        })
    return results


def main() -> None:
    ap = argparse.ArgumentParser(description="Preflight environment & workspace doctor.")
    ap.add_argument("--offline", action="store_true", help="Skip network auth status check")
    ap.add_argument("--json", action="store_true", help="Output compact JSON only")
    ap.add_argument("--workspace", help="Override workspace root to scan")
    ap.add_argument("--set-workspace", help="Save default workspace_root to global preferences")
    ap.add_argument("--test-pdf", action="store_true", help="Compile and validate a temporary Chinese handout")
    ap.add_argument("--repair", action="store_true", help="Run the platform installer and retest dependencies")
    args = ap.parse_args()
    if args.repair:
        if args.offline or args.json or args.set_workspace:
            ap.error("--repair cannot be combined with --offline, --json or --set-workspace")
        scripts = Path(__file__).resolve().parents[3] / "scripts"
        if os.name == "nt":
            cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                   "-File", str(scripts / "install.ps1"), "-Repair"]
        else:
            cmd = ["bash", str(scripts / "install.sh"), "--local"]
        raise SystemExit(subprocess.call(cmd))

    if args.set_workspace:
        save_global_prefs({"workspace_root": str(Path(args.set_workspace).expanduser().resolve())})

    prefs = load_global_prefs()
    ws_root = Path(args.workspace or prefs["workspace_root"]).expanduser().resolve()

    sjtu_cmd = find_sjtu_canvas_cmd()
    auth_info = None
    auth_err = None
    if sjtu_cmd and not args.offline:
        try:
            auth_info = run_sjtu_canvas(["status", "--classroom"], timeout=25)
        except Exception as e:
            auth_err = str(e)

    pil_ok = False
    try:
        from PIL import Image, ImageDraw, ImageStat  # noqa: F401
        pil_ok = True
    except ImportError:
        pass

    ffmpeg_exe = find_ffmpeg()
    cjk_fonts = check_cjk_fonts()
    xelatex_exe = shutil.which("xelatex")

    missing, fandol = tex_inventory() if xelatex_exe else (None, False)
    if fandol and "FandolSong" not in cjk_fonts:
        cjk_fonts.append("FandolSong")
    error = None
    ready = bool(xelatex_exe and cjk_fonts and missing == [])
    if args.test_pdf:
        error = test_pdf_build() if xelatex_exe else "xelatex missing"
        ready = not error  # Successful template builds take precedence over inventory heuristics.

    deps = {
        "sjtu_canvas_cli": bool(sjtu_cmd),
        "sjtu_canvas_cmd": " ".join(sjtu_cmd) if sjtu_cmd else None,
        "canvas_logged_in": bool(auth_info and auth_info.get("canvasConnected")),
        "classroom_logged_in": bool(auth_info and auth_info.get("classroomConnected")),
        "auth_error": auth_err,
        "pdftotext": bool(shutil.which("pdftotext")),
        "pdftoppm": bool(shutil.which("pdftoppm")),
        "pdfimages": bool(shutil.which("pdfimages")),
        "pillow": pil_ok,
        "ffmpeg": bool(ffmpeg_exe),
        "ffmpeg_path": ffmpeg_exe,
        "xelatex": bool(xelatex_exe),
        "cjk_fonts": cjk_fonts,
        "missing_tex_files": missing,
        "pdf_tested": args.test_pdf,
        "pdf_error": error,
        "pdf_ready": ready,
    }

    courses = scan_existing_courses(ws_root)
    report = {
        "preferences_path": str(GLOBAL_PREFS_PATH),
        "preferences": prefs,
        "workspace_root": str(ws_root),
        "deps": deps,
        "existing_courses": courses,
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if args.test_pdf and not ready:
            sys.exit(2)
        return

    print("=== SJTU Course Review Preflight Doctor ===")
    print(f"Workspace Root : {ws_root}")
    print(f"sjtu-canvas CLI: {'OK (' + deps['sjtu_canvas_cmd'] + ')' if deps['sjtu_canvas_cli'] else 'MISSING'}")
    if not args.offline and deps["sjtu_canvas_cli"]:
        if auth_err:
            print(f"Auth Status    : ERROR ({auth_err})")
        else:
            print(
                f"Auth Status    : Canvas={'OK' if deps['canvas_logged_in'] else 'NOT_LOGGED_IN'}, "
                f"Classroom={'OK' if deps['classroom_logged_in'] else 'NOT_READY'}"
            )
    print(f"PDF Tools      : pdftotext={'OK' if deps['pdftotext'] else 'MISSING'}, pdftoppm={'OK' if deps['pdftoppm'] else 'MISSING'}, pdfimages={'OK' if deps['pdfimages'] else 'MISSING'}")
    print(f"Vision/Capture : Pillow={'OK' if deps['pillow'] else 'MISSING'}, ffmpeg={'OK' if deps['ffmpeg'] else 'MISSING'}")
    print(
        f"PDF Compiler   : xelatex={'OK' if deps['xelatex'] else 'MISSING'}, "
        f"CJK Fonts={', '.join(cjk_fonts[:4]) if cjk_fonts else 'NONE'}"
    )
    if missing:
        print("Missing TeX files: " + ", ".join(missing))
    if args.test_pdf:
        print("PDF test       : " + ("OK (Chinese, formula, table, image)" if ready
                                     else "FAILED: " + (error or "missing TeX files")))
    if not ready:
        print("  [Markdown] PDF unavailable or unverified. Run sjtu-review preflight --repair to retry.")
    if args.test_pdf and not ready:
        sys.exit(2)

    print(f"\nExisting Courses in Workspace ({len(courses)}):")
    if not courses:
        print("  (none yet)")
    for c in courses:
        print(
            f"  - {c['name']} ({c['layout']}) | videos={c['raw_videos']} notes={c['period_notes']} "
            f"chapters={c['chapters_md']}md/{c['chapters_pdf']}pdf | {c['dir']}"
        )


if __name__ == "__main__":
    main()
