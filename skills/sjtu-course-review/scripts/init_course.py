#!/usr/bin/env python3
"""Step 0: Course discovery and full/incremental Canvas + Classroom sync (0 LLM tokens).
Supports:
  - list-courses: list current-term Canvas + Classroom courses side by side
  - sync: full or incremental fetch (5D Canvas metadata, files, assignment HTML details,
          announcements/discussions, syllabus, and Classroom AI transcripts)
  - Supports single-date/week catch-up via --dates YYYY-MM-DD ...
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (  # noqa: E402
    CourseLayout,
    load_global_prefs,
    load_json,
    render_dashboard,
    run_sjtu_canvas,
    save_json_atomic,
    slugify_course,
)


def cmd_list_courses(query: str | None) -> None:
    c_args = ["courses", "--latest"]
    if query:
        c_args += ["-q", query]
    canvas_res = run_sjtu_canvas(c_args, timeout=45)
    canvas_courses = canvas_res.get("courses", []) if isinstance(canvas_res, dict) else (canvas_res or [])

    r_args = ["classroom", "courses"]
    if query:
        r_args += ["-q", query]
    try:
        room_courses = run_sjtu_canvas(r_args, timeout=45) or []
    except Exception as e:
        room_courses = []
        print(f"[WARN] Classroom list failed: {e}", file=sys.stderr)

    print("=== Canvas Courses (Latest Term) ===")
    for idx, c in enumerate(canvas_courses, 1):
        print(
            f"  [{idx}] id={c.get('id')} | code={c.get('code')} | name={c.get('name')} | "
            f"term={c.get('term')} | score={c.get('currentScore')}"
        )

    print("\n=== Classroom Video Courses (v.sjtu.edu.cn) ===")
    for idx, c in enumerate(room_courses, 1):
        print(f"  [{idx}] id={c.get('id')} | code={c.get('code')} | name={c.get('name')}")


def compute_calendar_weeks(dates: list[str], term_start: str | None) -> dict[str, dict[str, Any]]:
    """Map each lecture date to lecture_seq (W01..Wnn) and academic_week (校历第X周)."""
    out: dict[str, dict[str, Any]] = {}
    if not dates:
        return out
    parsed = sorted(set(dates))
    start_date: dt.date | None = None
    inferred = False
    if term_start:
        start_date = dt.date.fromisoformat(term_start)
    else:
        # Default inference: Monday of the first lecture's week (Checkpoint 1 asks user to confirm!)
        first_d = dt.date.fromisoformat(parsed[0])
        start_date = first_d - dt.timedelta(days=first_d.weekday())
        inferred = True
    for seq, d_str in enumerate(parsed, 1):
        cur = dt.date.fromisoformat(d_str)
        acad_week = ((cur - start_date).days // 7) + 1
        out[d_str] = {
            "lecture_seq": seq,
            "lecture_tag": f"W{seq:02d}",
            "academic_week": acad_week,
            "calendar_inferred": inferred,
        }
    return out


def render_canvas_meta_markdown(
    cfg: dict[str, Any],
    syllabus: Any,
    announcements: list[dict],
    discussions: list[dict],
    assignments_full: list[dict],
    modules: list[dict],
    pages: list[dict],
) -> tuple[str, str]:
    """Generate clean, high-signal course_meta.md and assignments_all.md."""
    course_md = [
        f"# {cfg.get('course_code', '')}《{cfg.get('course_name', '')}》Canvas 课程元信息汇总",
        "",
        f"> **Canvas ID**：`{cfg.get('canvas_course_id')}` ｜ **Classroom ID**：`{cfg.get('classroom_course_id') or '—'}`  ",
        f"> **学期**：`{cfg.get('term', '')}` ｜ **教室**：`{cfg.get('room', '未知')}`",
        "",
        "---",
        "",
        "## 一、课程大纲（Syllabus）",
        "",
    ]
    syl_body = ""
    if isinstance(syllabus, dict):
        syl_body = (syllabus.get("syllabusMarkdown") or syllabus.get("syllabusBody") or syllabus.get("body") or "").strip()
    elif isinstance(syllabus, str):
        syl_body = syllabus.strip()
    course_md.append(syl_body if syl_body else "*Canvas 在线大纲为空（请检查已下载文件目录中是否有独立大纲 PDF/DOCX）。*")

    course_md.extend(["", "---", "", f"## 二、课程公告（共 {len(announcements)} 条）", ""])
    if not announcements:
        course_md.append("*暂无公告*")
    for a in announcements:
        course_md.append(f"### {a.get('title', '无标题')}（`{a.get('postedAt', '')[:10]}` · {a.get('author', '')}）")
        body = (a.get("detailMarkdown") or a.get("messagePreview") or "").strip()
        course_md.append(body if body else "*无正文*")
        course_md.append("")

    course_md.extend(["---", "", f"## 三、课程讨论（共 {len(discussions)} 条）", ""])
    if not discussions:
        course_md.append("*暂无讨论*")
    for d in discussions:
        course_md.append(f"- **{d.get('title', '无标题')}**（`{d.get('postedAt', '')[:10]}`，回复 {d.get('replyCount', 0)}）：{(d.get('messagePreview') or '')[:180]}")

    course_md.extend(["", "---", "", f"## 四、课程模块结构（共 {len(modules)} 个）", ""])
    for m in modules:
        course_md.append(f"- **{m.get('name', '')}**")
        for it in m.get("items") or []:
            course_md.append(f"  - [{it.get('type', '')}] {it.get('title', '')}")

    if pages:
        course_md.extend(["", "---", "", f"## 五、Wiki 页面（共 {len(pages)} 页）", ""])
        for pg in pages:
            course_md.append(f"- `{pg.get('url', '')}`: {pg.get('title', '')}")

    # Assignments markdown (includes full HTML->Markdown descriptions so inline problems are NEVER lost!)
    asgn_md = [
        f"# {cfg.get('course_code', '')}《{cfg.get('course_name', '')}》Canvas 全部作业清单与题面",
        "",
        "| ID | 作业名称 | 截止时间 | 满分 | 状态 / 成绩 |",
        "| :--- | :--- | :--- | :---: | :--- |",
    ]
    for a in assignments_full:
        due = (a.get("dueAt") or a.get("lockAt") or "—")[:16].replace("T", " ")
        pts = a.get("pointsPossible")
        st = a.get("statusLabel") or a.get("status") or ""
        sc = f" ({a.get('score')})" if a.get("score") is not None else ""
        asgn_md.append(f"| `{a.get('id')}` | {a.get('name', '')} | {due} | {pts if pts is not None else '—'} | {st}{sc} |")

    asgn_md.extend(["", "---", "", "## 作业详情正文（保留 Canvas 内联题干与公式）", ""])
    for idx, a in enumerate(assignments_full, 1):
        asgn_md.append(f"### {idx}. {a.get('name', '')}（ID: `{a.get('id')}`）")
        desc = (a.get("descriptionMarkdown") or "").strip()
        asgn_md.append(desc if desc else "*题干位于附件文件中，请查看 `_cache/canvas_text/` 对应无损解析文件。*")
        asgn_md.append("")

    return "\n".join(course_md) + "\n", "\n".join(asgn_md) + "\n"


def cmd_sync(args: argparse.Namespace) -> None:
    prefs = load_global_prefs()
    ws_root = Path(prefs["workspace_root"]).expanduser().resolve()

    # Fetch course metadata from Canvas if course_dir not given
    canvas_id = args.canvas_id
    classroom_id = args.classroom_id
    course_name = args.course_name or ""
    course_code = args.course_code or ""
    term = ""

    if canvas_id and (not course_name or not course_code):
        try:
            c_res = run_sjtu_canvas(["courses", "--latest"], timeout=45)
            c_list = c_res.get("courses", []) if isinstance(c_res, dict) else (c_res or [])
            for c in c_list:
                if int(c.get("id", -1)) == canvas_id:
                    course_name = course_name or c.get("name", "")
                    course_code = course_code or c.get("code", "")
                    term = c.get("term", "")
                    break
        except Exception:
            pass

    if args.course_dir:
        course_dir = Path(args.course_dir).expanduser().resolve()
    else:
        slug = slugify_course(course_code, course_name)
        course_dir = ws_root / slug

    ly = CourseLayout(course_dir)
    ly.ensure_dirs()

    cfg = load_json(ly.config_path, {}) or {}
    state = ly.load_index(ly.state_path, {}) or {}
    state.setdefault("downloaded_files", {})
    state.setdefault("exported_videos", {})
    state.setdefault("alerts", [])

    if canvas_id:
        cfg["canvas_course_id"] = canvas_id
    if classroom_id:
        cfg["classroom_course_id"] = classroom_id
    if course_name:
        cfg["course_name"] = course_name
    if course_code:
        cfg["course_code"] = course_code
    if term:
        cfg["term"] = term
    if args.term_start:
        cfg["term_start"] = args.term_start
    if args.discipline:
        cfg["discipline"] = args.discipline

    cid = cfg.get("canvas_course_id")
    rcid = cfg.get("classroom_course_id")

    new_files_count = 0
    new_videos_count = 0
    alerts: list[str] = []

    # 1. Sync Canvas 5D metadata & files
    if cid and not args.transcripts_only:
        print(f"[Step 0] Fetching Canvas 5D metadata for course {cid}...", flush=True)
        files_list = run_sjtu_canvas(["files", str(cid)], timeout=60) or []
        assignments_list = run_sjtu_canvas(["assignments", str(cid)], timeout=60) or []
        announcements_list = run_sjtu_canvas(["announcements", str(cid)], timeout=60) or []
        discussions_list = run_sjtu_canvas(["discussions", str(cid)], timeout=60) or []
        modules_list = run_sjtu_canvas(["modules", str(cid)], timeout=60) or []
        try:
            syllabus_data = run_sjtu_canvas(["syllabus", str(cid)], timeout=45)
        except Exception:
            syllabus_data = None
        try:
            pages_list = run_sjtu_canvas(["pages", str(cid)], timeout=45) or []
        except Exception:
            pages_list = []

        # Fetch full assignment descriptions (critical for inline HTML math problems!)
        assignments_full = []
        for a in assignments_list:
            aid = a.get("id")
            a_copy = dict(a)
            if aid:
                try:
                    detail = run_sjtu_canvas(["assignment", str(cid), str(aid)], timeout=30)
                    if isinstance(detail, dict):
                        a_copy["descriptionMarkdown"] = (
                            detail.get("descriptionMarkdown")
                            or detail.get("description")
                            or ""
                        )
                except Exception:
                    pass
            assignments_full.append(a_copy)

        # Fetch full announcement bodies if preview looks truncated
        for a in announcements_list:
            tid = a.get("id")
            if tid:
                try:
                    det = run_sjtu_canvas(["discussion", str(cid), str(tid)], timeout=30)
                    if isinstance(det, dict):
                        a["detailMarkdown"] = det.get("messageMarkdown") or det.get("message") or a.get("messagePreview", "")
                except Exception:
                    pass

        save_json_atomic(
            ly.canvas_meta / "raw_meta.json",
            {
                "files": files_list,
                "assignments": assignments_full,
                "announcements": announcements_list,
                "discussions": discussions_list,
                "modules": modules_list,
                "pages": pages_list,
            },
        )
        c_md, a_md = render_canvas_meta_markdown(
            cfg, syllabus_data, announcements_list, discussions_list, assignments_full, modules_list, pages_list
        )
        (ly.canvas_meta / "course_meta.md").write_text(c_md, encoding="utf-8")
        (ly.canvas_meta / "assignments_all.md").write_text(a_md, encoding="utf-8")

        # Incremental file download
        prev_files = state["downloaded_files"]
        for f in files_list:
            fid = str(f.get("id"))
            updated = f.get("updatedAt") or ""
            fname = f.get("name") or ""
            prev = prev_files.get(fid)
            if prev and prev.get("updatedAt") == updated and Path(prev.get("path", "")).exists():
                continue
            print(f"  Downloading Canvas file [{fid}] {fname}...", flush=True)
            try:
                dl = run_sjtu_canvas(["download", "--file", fid, "-d", str(ly.canvas_files)], timeout=120)
                local_p = dl.get("path") if isinstance(dl, dict) else str(ly.canvas_files / fname)
                prev_files[fid] = {"name": fname, "updatedAt": updated, "path": local_p}
                new_files_count += 1
            except Exception as e:
                alerts.append(f"文件 `{fname}` (ID `{fid}`) 下载失败：{e}")

    # 2. Sync Classroom video list & AI transcripts
    videos_list: list[dict] = []
    if rcid and not args.canvas_only:
        print(f"[Step 0] Fetching Classroom video list for course {rcid}...", flush=True)
        videos_list = run_sjtu_canvas(["classroom", "videos", str(rcid)], timeout=60) or []
        save_json_atomic(ly.canvas_meta / "classroom_videos.json", videos_list)

        # Detect classroom room name automatically
        rooms = [v.get("room") for v in videos_list if v.get("room")]
        if rooms and not cfg.get("room"):
            cfg["room"] = max(set(rooms), key=rooms.count)

        # Filter dates if single-week catch-up mode
        target_dates = set(args.dates) if args.dates else None
        prev_vids = state["exported_videos"]
        to_export = []
        all_dates = []
        for v in videos_list:
            vid = str(v.get("id"))
            start = v.get("start") or ""
            d_str = start[:10]
            if d_str:
                all_dates.append(d_str)
            if target_dates and d_str not in target_dates:
                continue
            prev = prev_vids.get(vid)
            if prev and Path(prev.get("path", "")).exists():
                continue
            to_export.append(vid)

        cfg["calendar_map"] = compute_calendar_weeks(all_dates, cfg.get("term_start"))

        if to_export:
            print(f"  Exporting {len(to_export)} new transcript(s)...", flush=True)
            # Export in batches of 15 to avoid command-line/network spikes
            for i in range(0, len(to_export), 15):
                batch = to_export[i : i + 15]
                res = run_sjtu_canvas(
                    ["classroom", "export-transcripts", *batch, "--course", str(rcid), "-d", str(ly.raw_transcripts)],
                    timeout=180,
                )
                items = res.get("results", []) if isinstance(res, dict) else []
                for it in items:
                    if it.get("status") == "saved" and it.get("path"):
                        prev_vids[str(it["videoId"])] = {"path": it["path"], "exportedAt": dt.datetime.now().isoformat()}
                        new_videos_count += 1
                    else:
                        alerts.append(f"录像 `{it.get('videoId')}` 字幕导出状态异常：{it.get('status')}")

    state["alerts"] = alerts
    state["last_sync_at"] = dt.datetime.now().isoformat()
    save_json_atomic(ly.config_path, cfg)
    ly.save_index(ly.state_path, state)
    render_dashboard(ly.root)

    # 3. Print concise 0-Token Volume & Effort Estimate Card
    raw_txts = sorted(ly.raw_transcripts.glob("*.txt"))
    total_chars = sum(len(p.read_text(encoding="utf-8", errors="ignore")) for p in raw_txts)
    dates_found = sorted({re.search(r"(\d{4}-\d{2}-\d{2})", p.name).group(1) for p in raw_txts if re.search(r"(\d{4}-\d{2}-\d{2})", p.name)})
    print("\n=== Step 0 Sync Complete (0 LLM Tokens) ===")
    print(f"Course Dir   : {ly.root}")
    print(f"Course       : {cfg.get('course_code', '')} {cfg.get('course_name', '')} | Room: {cfg.get('room', 'unknown')}")
    print(f"New Synced   : +{new_files_count} Canvas files, +{new_videos_count} transcripts")
    print(f"Total Local  : {len(dates_found)} week(s), {len(raw_txts)} period(s), {total_chars:,} raw chars")
    print("Budget       : run preprocess, then sjtu-review estimate --course-dir "
          f'"{ly.root}" --task full (add --codex-session for current Codex usage).')
    if cfg.get("calendar_map"):
        sample_first = next(iter(cfg["calendar_map"].items()))
        if sample_first[1].get("calendar_inferred"):
            print(f"[Checkpoint 1] Calendar week auto-inferred from first lecture {sample_first[0]} (pass --term-start YYYY-MM-DD to align exact SJTU academic week 1).")
    print(f"Dashboard    : {ly.dashboard}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Step 0: SJTU Canvas + Classroom course discovery & sync.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ls = sub.add_parser("list-courses", help="List current-term Canvas & Classroom courses")
    p_ls.add_argument("-q", "--query", help="Filter by course name/code")

    p_sync = sub.add_parser("sync", help="Full or incremental sync of a course")
    p_sync.add_argument("--course-dir", help="Target course directory (auto-generated in workspace_root if omitted)")
    p_sync.add_argument("--canvas-id", type=int, help="Canvas course ID")
    p_sync.add_argument("--classroom-id", type=int, help="Classroom video course ID")
    p_sync.add_argument("--course-name", help="Human-readable course name")
    p_sync.add_argument("--course-code", help="Course code (e.g. ME6540)")
    p_sync.add_argument("--term-start", help="Monday of SJTU academic week 1 (YYYY-MM-DD)")
    p_sync.add_argument("--discipline", choices=["engineering", "math", "cs", "english", "general"], default="general")
    p_sync.add_argument("--dates", nargs="*", help="Only export transcripts for specific dates (catch-up mode)")
    p_sync.add_argument("--canvas-only", action="store_true")
    p_sync.add_argument("--transcripts-only", action="store_true")

    args = ap.parse_args()
    if args.cmd == "list-courses":
        cmd_list_courses(args.query)
    elif args.cmd == "sync":
        cmd_sync(args)


if __name__ == "__main__":
    main()
