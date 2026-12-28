#!/usr/bin/env python3
"""Shared utilities, path layout resolver, state management, and DASHBOARD.md renderer
for the sjtu-course-review skill. Pure Python stdlib only."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from _platform import install_home, safe_name

SKILL_ROOT = Path(__file__).resolve().parent.parent
REFERENCES_DIR = SKILL_ROOT / "references"
GLOBAL_PREFS_PATH = install_home() / "preferences.json"

DEFAULT_GLOBAL_PREFS: dict[str, Any] = {
    "workspace_root": str(Path.home() / "final_review"),
    "default_output_format": "md+pdf",
    "default_view5_align": True,
    "default_pilot_first": True,
    "pdf_theme": "two-tone-scholarly",
}


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def save_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_global_prefs() -> dict[str, Any]:
    prefs = dict(DEFAULT_GLOBAL_PREFS)
    saved = load_json(GLOBAL_PREFS_PATH, {})
    if isinstance(saved, dict):
        prefs.update(saved)
    return prefs


def save_global_prefs(updates: dict[str, Any]) -> dict[str, Any]:
    prefs = load_global_prefs()
    prefs.update(updates)
    save_json_atomic(GLOBAL_PREFS_PATH, prefs)
    return prefs


def find_sjtu_canvas_cmd() -> list[str] | None:
    """Locate sjtu-canvas executable across PATH, ~/.local/bin, or local repo."""
    if os.name == "nt":
        # Prefer Node directly; never concatenate course data into a shell command.
        node = shutil.which("node.exe")
        js = os.environ.get("SJTU_REVIEW_CANVAS_JS")
        for path in ([Path(js)] if js else []) + [Path.home() / ".sjtu-canvas/repo/dist/cli/index.js"]:
            if node and path.is_file():
                return [node, str(path)]
        native = shutil.which("sjtu-canvas.exe")
        if native:
            return [native]
        shim = shutil.which("sjtu-canvas.cmd")
        if shim and node:
            entry = Path(shim).parent / "node_modules/sjtu-canvas-mcp/dist/cli/index.js"
            if entry.is_file():
                return [node, str(entry)]
        return None
    exe = shutil.which("sjtu-canvas")
    if exe:
        return [exe]
    local_bin = Path.home() / ".local" / "bin" / "sjtu-canvas"
    if local_bin.exists() and os.access(local_bin, os.X_OK):
        return [str(local_bin)]
    repo_cli = Path.home() / ".sjtu-canvas" / "repo" / "dist" / "cli" / "index.js"
    node = shutil.which("node")
    if repo_cli.exists() and node:
        return [node, str(repo_cli)]
    return None


def run_sjtu_canvas(args: list[str], timeout: int = 90) -> Any:
    cmd_base = find_sjtu_canvas_cmd()
    if not cmd_base:
        raise RuntimeError(
            "sjtu-canvas CLI not found. Install via https://github.com/Uniseem/sjtu-canvas-mcp "
            "or run sjtu-review preflight --repair."
        )
    proc = subprocess.run(
        cmd_base + args,
        capture_output=True,
        encoding="utf-8-sig",
        timeout=timeout,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"sjtu-canvas {' '.join(args)} failed (code {proc.returncode}): {err}")
    out = proc.stdout.strip()
    if not out:
        return None
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return out


def find_ffmpeg() -> str | None:
    preferred = os.getenv("SJTU_REVIEW_FFMPEG")
    if preferred and Path(preferred).is_file():
        return preferred
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def slugify_course(code: str, name: str) -> str:
    code_clean = re.sub(r"[^A-Za-z0-9]+", "_", code).strip("_").lower()
    name_clean = re.sub(r"[^\w\u4e00-\u9fff]+", "_", name).strip("_").lower()
    if code_clean and name_clean and code_clean not in name_clean:
        return f"{code_clean}_{name_clean}"[:60]
    return safe_name((code_clean or name_clean or "sjtu_course")[:60])


class CourseLayout:
    """Resolves paths for both the clean user-facing layout (_cache/) and legacy flat layouts."""

    def __init__(self, course_dir: str | Path, force_clean: bool = False):
        self.root = Path(course_dir).expanduser().resolve()
        # Detect legacy flat layout (existing courses with raw_transcripts/ directly under root)
        is_legacy = (
            not force_clean
            and not (self.root / "_cache").exists()
            and ((self.root / "raw_transcripts").exists() or (self.root / "cleaned").exists())
        )
        self.is_legacy = is_legacy
        self.cache = self.root if is_legacy else (self.root / "_cache")

        # User-facing directories
        self.dashboard = self.root / "DASHBOARD.md"
        self.summary_dir = (self.root / "summary") if is_legacy else (self.root / "01_总览与考纲")
        self.chapters_dir = (self.root / "chapters") if is_legacy else (self.root / "02_终极复习讲义")
        self.cheatsheet_dir = (self.root / "cheatsheet") if is_legacy else (self.root / "03_考前速查与一页纸")
        self.extra_dir = self.root / "extra_materials"

        # Cache & intermediate directories
        self.config_path = self.cache / "course_config.json"
        self.state_path = self.cache / "state.json"
        self.weeks_index_path = self.cache / "weeks_index.json"
        if is_legacy and not self.weeks_index_path.exists() and (self.root / "weeks_1_10_index.json").exists():
            self.weeks_index_path = self.root / "weeks_1_10_index.json"

        self.canvas_files = self.cache / "canvas_files"
        self.canvas_meta = self.cache / "canvas_meta"
        self.canvas_text = self.cache / "canvas_text"
        self.raw_transcripts = self.cache / "raw_transcripts"
        self.cleaned_dir = self.cache / "cleaned"
        self.signals_dir = self.cache / "signals"
        self.ppt_sheets_dir = self.cache / "ppt_sheets"
        self.frames_dir = self.cache / "frames"
        self.alignment_dir = self.cache / "alignment"
        self.period_notes_dir = (self.cache / "notes") if is_legacy else (self.cache / "period_notes")
        self.slices_dir = self.cache / "slices"

    def _index_paths(self, value, writing, key=""):
        """Persist course-local references portably, expand only known path fields."""
        if key == "paraMeta":
            return value
        if isinstance(value, dict):
            return {k: self._index_paths(v, writing, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self._index_paths(v, writing, key) for v in value]
        if not isinstance(value, str) or key not in {
            "cleanedPath", "path", "pdf", "sheets_dir", "sheet", "checklist_path", "extra_sheets"
        }:
            return value
        if writing:
            try:
                return Path(value).relative_to(self.root).as_posix()
            except ValueError:
                return value
        # Legacy indices may have absolute paths from another OS or an old copy.
        parts = value.replace("\\", "/").split("/")
        if ".." in parts:
            return value
        for i, part in enumerate(parts):
            if part in {"cleaned", "frames", "raw_transcripts", "ppt_sheets",
                        "canvas_files", "slices", "extra_materials"}:
                base = self.extra_dir if part == "extra_materials" else self.cache / part
                candidate = base.joinpath(*parts[i+1:])
                if candidate.exists() or i == 0 or parts[i-1] == "_cache":
                    return str(candidate)
        return value

    def load_index(self, path, default):
        key = "extra_sheets" if path.name == "extra_slides_manifest.json" else ""
        data = load_json(path, default)
        if key and isinstance(data, dict):
            return {k: self._index_paths(v, False, key) for k, v in data.items()}
        return self._index_paths(data, False)

    def save_index(self, path, data):
        if path.name == "extra_slides_manifest.json":
            data = {k: self._index_paths(v, True, "extra_sheets") for k, v in data.items()}
        else:
            data = self._index_paths(data, True)
        save_json_atomic(path, data)

    def ensure_dirs(self) -> None:
        for d in [
            self.root,
            self.summary_dir,
            self.chapters_dir,
            self.cheatsheet_dir,
            self.extra_dir,
            self.cache,
            self.canvas_files,
            self.canvas_meta,
            self.canvas_text,
            self.raw_transcripts,
            self.cleaned_dir,
            self.signals_dir,
            self.ppt_sheets_dir,
            self.frames_dir,
            self.alignment_dir,
            self.period_notes_dir,
            self.slices_dir,
        ]:
            d.mkdir(parents=True, exist_ok=True)


def render_dashboard(course_dir: str | Path) -> Path:
    """Auto-generate or refresh the user-facing DASHBOARD.md from disk state."""
    ly = CourseLayout(course_dir)
    cfg = load_json(ly.config_path, {}) or {}
    from _review import coverage
    report = coverage(ly)
    state = load_json(ly.state_path, {}) or {}
    weeks_idx = load_json(ly.weeks_index_path, {}) or {}

    course_name = cfg.get("course_name") or ly.root.name
    course_code = cfg.get("course_code") or ""
    term = cfg.get("term") or ""
    room = cfg.get("room") or "待探测"
    instructor = cfg.get("instructor") or ""
    canvas_id = cfg.get("canvas_course_id")
    classroom_id = cfg.get("classroom_course_id")

    raw_count = len(list(ly.raw_transcripts.glob("*.txt"))) if ly.raw_transcripts.exists() else 0
    cleaned_count = len(list(ly.cleaned_dir.glob("*_p*.md"))) if ly.cleaned_dir.exists() else 0
    period_notes = sorted(ly.period_notes_dir.glob("*_p*_lossless.md")) if ly.period_notes_dir.exists() else []
    note_count = len(period_notes)

    boards_manifest = load_json(ly.frames_dir / "boards_manifest.json", {}) or {}
    if not boards_manifest and (ly.frames_dir / "weeks_1_10" / "boards_manifest.json").exists():
        boards_manifest = load_json(ly.frames_dir / "weeks_1_10" / "boards_manifest.json", {}) or {}
    board_count = sum(len(v) for v in boards_manifest.values()) if isinstance(boards_manifest, dict) else 0

    align_data = load_json(ly.alignment_dir / "period_ppt_timeline.json", {}) or {}
    aligned_count = len(align_data) if isinstance(align_data, dict) else 0

    summary_files = sorted(ly.summary_dir.glob("*.md")) if ly.summary_dir.exists() else []
    chapter_mds = sorted(ly.chapters_dir.glob("Ch*.md")) if ly.chapters_dir.exists() else []
    chapter_pdfs = sorted(ly.chapters_dir.glob("Ch*.pdf")) if ly.chapters_dir.exists() else []
    cheatsheet_files = (
        sorted(p for p in ly.cheatsheet_dir.iterdir() if p.is_file())
        if ly.cheatsheet_dir.exists()
        else []
    )
    extra_files = (
        sorted(p for p in ly.extra_dir.iterdir() if p.is_file() and not p.name.startswith("."))
        if ly.extra_dir.exists()
        else []
    )

    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    title_prefix = f"{course_code}《{course_name}》" if course_code else f"《{course_name}》"

    lines = [
        f"# {title_prefix} 课程复习驾驶舱",
        "",
        f"> **更新于**：{now_str}  ",
        f"> **学期 / 教室 / 教师**：{term or '未知'} ｜ {room}" + (f" ｜ {instructor}" if instructor else "") + "  ",
        f"> **平台 ID**：Canvas `{canvas_id or '—'}` ｜ Classroom `{classroom_id or '—'}`",
        "",
        "---",
        "",
        "## 一、流水线进度一览",
        "",
        "| 阶段 | 状态 | 统计 |",
        "| :--- | :---: | :--- |",
        f"| **Step 0 原始采集** | {'✅' if raw_count else '⬜'} | 原始字幕 `{raw_count}` 节 ｜ Canvas 文件 `{len(list(ly.canvas_files.glob('*'))) if ly.canvas_files.exists() else 0}` 份 |",
        f"| **Step 1 清洗与考务底账** | {'✅' if cleaned_count and cleaned_count >= raw_count else ('🔄' if cleaned_count else '⬜')} | 已清洗 `{cleaned_count}/{raw_count}` 节 ｜ 周次 `{len(weeks_idx)}` 周 |",
        f"| **Step 2 黑板采集与投屏对齐** | {'✅' if (board_count or aligned_count) else '⬜'} | 保留黑板 `{board_count}` 张 ｜ PPT 自动对齐 `{aligned_count}/{raw_count}` 节 |",
        f"| **Step 3 底稿核验** | {'✅' if report['ok'] else '🔄'} | 通过 `{report['passed']}/{raw_count}` 节 ｜ 考试候选已核 `{report['reviewed']}/{report['candidates']}` ｜ 资料异常 {len(report['inventory_issues'])} |",
        f"| **Step 4 全学期总览与考纲** | {'✅' if len(summary_files) >= 2 else ('🔄' if summary_files else '⬜')} | 总控文档 `{len(summary_files)}` 份 |",
        f"| **Step 5–6 终极复习讲义** | {'✅' if chapter_mds else '⬜'} | Markdown `{len(chapter_mds)}` 章 ｜ PDF `{len(chapter_pdfs)}` 份 |",
        f"| **Step 7 考前一页纸 / 衍生** | {'✅' if cheatsheet_files else '⬜'} | 衍生速查文件 `{len(cheatsheet_files)}` 份 |",
        "",
        "---",
        "",
        "## 二、核心成品直达目录",
        "",
        "### 1. 总览与考纲（`01_总览与考纲/`）",
    ]

    if summary_files:
        for p in summary_files:
            lines.append(f"- [{p.name}]({p.as_uri()})")
    else:
        lines.append("- *尚未生成（完成 Step 3 后运行 Step 4 生成主线总图与三色考纲总表）*")

    lines.extend(["", "### 2. 终极复习讲义（`02_终极复习讲义/`）"])
    if chapter_mds or chapter_pdfs:
        by_stem: dict[str, dict[str, Path]] = {}
        for p in chapter_mds:
            by_stem.setdefault(p.stem, {})["md"] = p
        for p in chapter_pdfs:
            by_stem.setdefault(p.stem, {})["pdf"] = p
        for stem in sorted(by_stem):
            item = by_stem[stem]
            links = []
            if "pdf" in item:
                links.append(f"[PDF]({item['pdf'].as_uri()})")
            if "md" in item:
                links.append(f"[Markdown]({item['md'].as_uri()})")
            lines.append(f"- **{stem}**：{' · '.join(links)}")
    else:
        lines.append("- *尚未生成（完成 Step 4 确认章节划分后开始按章独立编写）*")

    lines.extend(["", "### 3. 考前速查与一页纸（`03_考前速查与一页纸/`）"])
    if cheatsheet_files:
        for p in cheatsheet_files:
            lines.append(f"- [{p.name}]({p.as_uri()})")
    else:
        lines.append("- *按需生成：对 AI 说「帮我生成本课考前一页纸公式卡」即可*")

    lines.extend(["", "### 4. 外部补充资料投递箱（`extra_materials/`）"])
    if extra_files:
        for p in extra_files:
            lines.append(f"- [{p.name}]({p.as_uri()})")
    else:
        lines.append("- *目前为空：可随时拖入微信群考前通知截图、往年真题 PDF 或电子教材，然后让 AI「融合 extra_materials 新资料」*")

    # Smart next-step recommendation
    if raw_count == 0:
        next_hint = "运行 Step 0 同步课程文件与录像字幕。"
    elif report["inventory_issues"] or cleaned_count < raw_count:
        next_hint = "运行 Step 1 清洗字幕、无损解析作业与生成 PPT 拼图。"
    elif note_count == 0:
        next_hint = "运行 Step 2（或先跑最近 1 周样板）并启动 Step 3 单节零丢失精提。"
    elif not report["ok"]:
        next_hint = f"断点续跑 Step 3（运行 audit check-coverage，定点补全待核课次）。"
    elif len(summary_files) < 2:
        next_hint = "运行 Step 4 生成《全学期授课主线总图》与《课程考情及三色考纲总表》。"
    else:
        next_hint = "继续编写下一章终极复习讲义，或增量同步新上传的课程录像与文件。"

    pending_notes = state.get("alerts", []) + report["inventory_issues"][:5]
    lines.extend([
        "",
        "---",
        "",
        "## 三、下一步建议与跨对话 / 跨模型接力",
        "",
        f"- **当前推荐动作**：{next_hint}",
        f"- **同模型换新对话续接**：直接对 AI 说：`继续《{course_name}》的课程复习流程（目录：{ly.root}）`，AI 会自动读取本页与 `_cache/state.json`，按需继续。",
    ])
    if report["ok"] and raw_count > 0:
        lines.append(
            f"- **阶段三跨模型接力指令（跳过 Step 0–3，直接用强模型开新对话复制发送）**："
            f"`《{course_name}》的前三步底稿已全部核验落盘（目录：{ly.root}），跳过 Step 0–3，直接按 sjtu-course-review 接力生成全课考纲与分章终极复习讲义（或改为：只写第 X 章讲义），编译前必过 check-handout。`"
        )
    elif cleaned_count >= raw_count and raw_count > 0 and note_count == 0:
        lines.append(
            f"- **阶段二建底稿库指令（推荐轻量模型接力跑 Step 3）**："
            f"`《{course_name}》的 Step 0–2 资料已就绪（目录：{ly.root}），请先用轻量模型把全部课次的 Step 3 逐节底稿跑完并通过 check-coverage 落盘，先不写讲义。`"
        )
    stale = load_json(ly.slices_dir / "stale_chapters.json", [])
    unchecked = [p.name.split("_")[0] for p in ly.slices_dir.glob("Ch*_checklist.md")
                 if re.search(r"^- \[ \] ", p.read_text(encoding="utf-8"), re.M)]
    if stale or unchecked:
        pending_notes.append("索引变更或清单未核对：" + "、".join(sorted(set(stale + unchecked))))
    for al in pending_notes:
        lines.append(f"- **提醒**：{al}")

    ly.dashboard.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ly.dashboard
