"""Inspect and release regenerable slide PNGs only. Never remove a course directory."""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
from pathlib import Path

from _common import CourseLayout, load_global_prefs, load_json, save_json_atomic

RENDER = re.compile(r"(?:_pages/page-\d+|sheet_\d+_P\d+-P\d+)\.png")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def record_render(folder, pdf, paths):
    files = {p.relative_to(folder).as_posix(): digest(p) for p in paths}
    save_json_atomic(folder / "rendered.json", {"source": digest(pdf), "files": files})


def decks(ly):
    index = ly.load_index(ly.ppt_sheets_dir / "pdf_index.json", []) or []
    for item in index:
        if item.get("skipped_textbook") or not item.get("pdf"):
            continue
        folder = ly.ppt_sheets_dir / item["tag"]
        pdf = Path(item["pdf"])
        if (folder.resolve().parent != ly.ppt_sheets_dir or folder.resolve() != folder
                or pdf.resolve().parent not in (ly.canvas_files, ly.extra_dir)
                or pdf.suffix.lower() != ".pdf"):
            continue
        meta = load_json(folder / "rendered.json", {})
        if isinstance(meta, dict) and meta.get("source") and isinstance(meta.get("files"), dict) and meta["files"]:
            yield folder, pdf, meta


def restore(ly):
    """Called before a consumer needs slides. Missing tools never silently drop evidence."""
    for folder, pdf, meta in decks(ly):
        if not meta.get("released"):
            continue
        if not pdf.is_file() or digest(pdf) != meta["source"]:
            raise SystemExit(f"课件已变更或缺失，请核对原件并重新 preprocess：{pdf}")
        from preprocess_course import Image, extract_pdf_text, render_pdf_sheets
        if not Image or not all(shutil.which(n) for n in ("pdftotext", "pdftoppm")):
            raise SystemExit("重建课件图片需要 Poppler 和 Pillow，请运行 sjtu-review preflight --repair")
        text, count, _ = extract_pdf_text(pdf, ly.canvas_text)
        render_pdf_sheets(pdf, text, ly.ppt_sheets_dir, max_slide_pages=count)


def inspect_cache(ly, clean=False):
    size = 0
    for folder, pdf, meta in decks(ly):
        if meta.get("released") or not pdf.is_file() or digest(pdf) != meta["source"]:
            continue
        candidates = []
        for rel, recorded in meta["files"].items():
            p = folder / rel
            if not RENDER.fullmatch(rel) or p.resolve() != p or not p.is_file() or digest(p) != recorded:
                break
            candidates.append(p)
        else:
            size += sum(p.stat().st_size for p in candidates)
            if clean:
                meta["released"] = True
                save_json_atomic(folder / "rendered.json", meta)
                for path in candidates:
                    path.unlink()
    return size


def main():
    parser = argparse.ArgumentParser(description="Inspect or remove verified, reproducible slide images")
    parser.add_argument("action", choices=("status", "clean"))
    parser.add_argument("--course-dir", type=Path)
    args = parser.parse_args()
    clean = args.action == "clean"
    if args.course_dir:
        roots = [args.course_dir.expanduser()]
    elif clean:
        parser.error("clean 必须指定 --course-dir")
    else:
        base = Path(load_global_prefs()["workspace_root"]).expanduser()
        roots = sorted(base.iterdir()) if base.is_dir() else []
    for root in roots:
        ly = CourseLayout(root)
        if not ly.ppt_sheets_dir.is_dir():
            continue
        size = inspect_cache(ly, clean)
        print(f"{ly.root}  {'已清理' if clean else '可重建的课件图片'} {size / 2**20:.1f} MiB")


if __name__ == "__main__":
    main()
