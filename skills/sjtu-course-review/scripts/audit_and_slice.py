#!/usr/bin/env python3
"""Zero-token coverage gate, mechanical schema slicer, chapter packager, and dashboard refresher.
Subcommands:
  - build-period-bundle : prints exact minimal input file list + 1-line PPT alignment hint for a single period (Step 3)
  - check-coverage      : 0-Token §-paragraph coverage gate on period_notes/*.md (Step 3C)
  - slice-summary       : 0-Token mechanical schema slicer producing lean Pack A & Pack B for Step 4
  - slice-chapter       : 0-Token chapter packager + zero-loss Coverage Checklist for Step 5
  - refresh-dashboard   : updates DASHBOARD.md
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (  # noqa: E402
    CourseLayout,
    load_json,
    render_dashboard,
    save_json_atomic,
)


from _review import (coverage, evidence_rows, fingerprint, inspect_period, inventory,
                     parse_sections, period_key, NOTE_SUFFIX)


def cmd_build_period_bundle(args: argparse.Namespace) -> None:
    """Output exact minimal inputs for 1 period (eliminates overlapping PPT sheets!)."""
    ly = CourseLayout(args.course_dir)
    entries, problems = inventory(ly, args.dates)
    if problems:
        print("资料存在缺口：" + "；".join(problems[:10]), file=sys.stderr)
    if not entries or any(x.startswith(("重复课次", "字幕已变更")) for x in problems):
        sys.exit("请先重新 preprocess 或修复冲突课次")
    if any("candidates" not in v or not v.get("digest") for v in entries):
        sys.exit("请先 preprocess 更新旧索引")
    weeks = {}
    for v in entries:
        if not v.get("paraMeta") or not Path(v["cleanedPath"]).is_file():
            print(f"{period_key(v)} 无可用清洗字幕，跳过并保留缺口", file=sys.stderr)
            continue
        weeks.setdefault(v["date"], []).append(v)
    boards_all = load_json(ly.frames_dir / "boards_manifest.json", {}) or {}
    extra_all = load_json(ly.frames_dir / "extra_slides_manifest.json", {}) or {}
    align_all = load_json(ly.alignment_dir / "period_ppt_timeline.json", {}) or {}
    pdf_index = load_json(ly.ppt_sheets_dir / "pdf_index.json", []) or []
    pdf_by_tag = {it["tag"]: it for it in pdf_index}

    target_dates = args.dates if args.dates else sorted(weeks.keys())
    bundles = []
    saved = []
    for dt_str in target_dates:
        vids = weeks.get(dt_str, [])
        w_boards = boards_all.get(dt_str, [])
        for v in vids:
            p = v["period"]
            if args.period and p != args.period:
                continue
            key = f"{dt_str}_p{p:02d}"
            al = align_all.get(key, {})
            p_boards = [b["path"] for b in w_boards if b.get("period") == p]
            p_extra = extra_all.get(key, [])

            out_note = ly.period_notes_dir / f"{key}_lossless.md"
            issues, _ = inspect_period(ly, key, v, p_boards, al, p_extra)
            if args.pending and not issues:
                continue
            # Resolve ONLY the PPT sheets & text slices actually covered in this period
            ppt_sheets: list[str] = []
            ppt_text_refs: list[dict] = []
            for r in al.get("ppt_ranges", []):
                tag, p0, p1 = r["tag"], r["p_start"], r["p_end"]
                mf = ly.ppt_sheets_dir / tag / "manifest.json"
                if mf.exists():
                    for item in load_json(mf, []) or []:
                        if any(p0 <= pg <= p1 for pg in item.get("pages", [])):
                            if item["sheet"] not in ppt_sheets:
                                ppt_sheets.append(item["sheet"])
                pinfo = pdf_by_tag.get(tag)
                if pinfo:
                    txt_p = ly.canvas_text / (Path(pinfo["name"]).stem + ".txt")
                    if txt_p.exists():
                        ppt_text_refs.append({"tag": tag, "text_path": str(txt_p), "p_start": p0, "p_end": p1})

            # Materialize actual page slices, so agents cannot accidentally reread the whole deck.
            if args.save and ppt_text_refs:
                parts = []
                for ref in ppt_text_refs:
                    deck = Path(ref["text_path"]).read_text(encoding="utf-8")
                    for page in re.split(r"(?=^--- \[P\d+\] ---)", deck, flags=re.M):
                        match = re.match(r"--- \[P(\d+)\] ---", page)
                        if match and ref["p_start"] <= int(match[1]) <= ref["p_end"]:
                            parts.append(ref["tag"] + " " + page.strip())
                ly.slices_dir.mkdir(parents=True, exist_ok=True)
                slide_path = ly.slices_dir / (key + "_slides.txt")
                slide_path.write_text("\n".join(parts), encoding="utf-8")
                ppt_text_refs = [{"text_path": str(slide_path)}]
            bundles.append({
                "key": key,
                "date": dt_str,
                "week": v.get("week"),
                "academic_week": v.get("academic_week"),
                "period": p,
                "videoId": v.get("videoId"),
                "already_done": not issues,
                "action": "reuse" if not issues else "patch" if out_note.exists() else "extract",
                "issues": issues, "digest": v.get("digest"),
                "assignments": str(ly.canvas_meta / "assignments_all.md") if (ly.canvas_meta / "assignments_all.md").is_file() else None,
                "output_note_path": str(out_note),
                "cleaned_transcript": v["cleanedPath"],
                "para_count": v.get("paraCount", 0),
                "one_line_ppt_hint": al.get("one_line_hint", "未运行 view-5 对齐（请按课程进度对应 PPT）"),
                "ppt_sheets_visual": ppt_sheets,
                "ppt_text_refs": ppt_text_refs,
                "blackboard_images": p_boards,
                "extra_screen_sheets": p_extra,
            })

    if args.save:
        for item in bundles:
            target = ly.slices_dir / (item["key"] + "_input.json")
            save_json_atomic(target, item)
            saved.append(target.name)
        save_json_atomic(ly.slices_dir / "batch.json", saved)
        print(f"{len(bundles)} bundles → {ly.slices_dir}/*_input.json")
    else:
        print(json.dumps(bundles, ensure_ascii=False, indent=2))


def cmd_check_coverage(args: argparse.Namespace) -> None:
    ly = CourseLayout(args.course_dir)
    report = coverage(ly, args.dates)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["ok"]:
        sys.exit(1)


def build_index(ly):
    """Derive one reusable index from Markdown. Legacy entries remain explicitly unverified."""
    entries, problems = inventory(ly)
    by_key = {period_key(v): v for v in entries}
    items, warnings = [], list(problems)
    for note in sorted(ly.period_notes_dir.glob("*_p*" + NOTE_SUFFIX)):
        previous_count = len(items)
        key = note.name[:-len(NOTE_SUFFIX)]
        secs, unknown = parse_sections(note.read_text(encoding="utf-8"))
        if unknown or not secs:
            warnings.append(f"{key} 未识别标题 {unknown or '无二级标题'}")
        v = by_key.get(key, {})
        candidates = {c["id"]: c for c in v.get("candidates", [])}
        def add(section, text, **data):
            uid = fingerprint(f"{key}/{section}/{text}".encode())
            items.append(dict(id=uid, key=key, section=section, text=text, **data))

        for fields in evidence_rows(secs.get(5, "")):
            if len(fields) != 7 or fields[3] == "排除":
                continue
            ref, chapter, topic, kind, level, quote, claim = fields
            c = candidates.get(ref, {})
            pno = c.get("para") or (int(ref[1:]) if ref.startswith("§") else 0)
            stamp = next((p["start"] for p in v.get("paraMeta", []) if p["id"] == pno), None)
            mmss = f"{stamp//60:02d}:{stamp%60:02d}" if stamp is not None else "?"
            add(5, f"{ref} §{pno:02d} {mmss} {chapter} {topic} [{kind}/{level}] {claim}「{quote}」",
                topic=topic, chapter=chapter, kind=kind, quote=quote, ref=ref)
        if 5 in secs and not list(evidence_rows(secs[5])) and "无候选" not in secs[5]:
            warnings.append(key + " 第五板块待迁移核对")
            for line in secs[5].splitlines():
                if len(line.strip()) > 6 and not re.fullmatch(r"[|: -]+", line):
                    add(5, "旧稿待核 " + line.strip(), chapter="待定", kind="待核")
        for section in (1,2,3,4,6,7):
            for line in secs.get(section, "").splitlines():
                line = line.strip()
                if not line or re.match(r"^(本节无|本节未|无$|[-*] 无$)", line):
                    continue
                if line.startswith(("- [", "* [")) or re.match(r"^(?:### |[-*] |[0-9]+[.、] |\|[^-:])", line):
                    if section in (3,4,6) and not re.match(r"^(### |[-*] (?:\[|\*\*例))", line):
                        continue
                    add(section, line)
        if len(items) == previous_count:
            warnings.append(key + " 没有可提取条目")
    unique = list({x["id"]: x for x in items}.values())
    ly.slices_dir.mkdir(parents=True, exist_ok=True)
    fp = ly.slices_dir / "highlights.jsonl"
    tmp = fp.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in unique), encoding="utf-8")
    tmp.replace(fp)
    save_json_atomic(ly.slices_dir / "index_warnings.json", warnings)
    stale = []
    for fp in ly.slices_dir.glob("Ch*_manifest.json"):
        mf = load_json(fp, {}) or {}
        if not mf.get("period_keys") or {x["id"] for x in chapter_items(
                unique, mf["chapter"], mf["period_keys"])} != set(mf.get("item_ids", [])):
            stale.append(fp.name.split("_")[0])
    save_json_atomic(ly.slices_dir / "stale_chapters.json", stale)
    if stale:
        print("有新证据或清单需更新：" + ", ".join(stale), file=sys.stderr)
    if warnings:
        print(f"⚠ {len(warnings)} 项需核对，详见 index_warnings.json", file=sys.stderr)
    return unique


def cmd_index(args):
    ly = CourseLayout(args.course_dir)
    items = build_index(ly)
    print(f"{len(items)} 条 → {ly.slices_dir / 'highlights.jsonl'}（索引不代表审核通过）")


def require_coverage(ly):
    report = coverage(ly)
    if not report["ok"]:
        sys.exit("资料或底稿未核完，请运行 audit check-coverage；可先 audit index 仅建索引。")


def cmd_slice_summary(args: argparse.Namespace) -> None:
    """0-Token mechanical schema slicer producing compact Bundle A (Map) & Bundle B (Exam/Shortcuts/Errata) for Step 4."""
    ly = CourseLayout(args.course_dir)
    ly.slices_dir.mkdir(parents=True, exist_ok=True)
    cfg = load_json(ly.config_path, {}) or {}
    require_coverage(ly)
    items = build_index(ly)
    notes = list(ly.period_notes_dir.glob("*_p*_lossless.md"))
    raw_total_chars = sum(len(p.read_text(encoding="utf-8")) for p in notes)
    bundle_a = ["# 课次与章节映射", json.dumps(cfg.get("calendar_map", {}), ensure_ascii=False)]
    bundle_b = ["# 考情、掌握要求、捷径与勘误（同主题逐条保留来源及限定词）"]
    meta = ly.canvas_meta / "course_meta.md"
    if meta.is_file():
        bundle_b.append(meta.read_text(encoding="utf-8"))
    assignments = ly.canvas_meta / "assignments_all.md"
    if assignments.is_file():
        bundle_a.append("作业题面 " + str(assignments))
        bundle_a.extend(l for l in assignments.read_text(encoding="utf-8").splitlines() if l.startswith("### "))
    for item in items:
        section, line = item["section"], item["text"]
        if section == 1:
            bundle_a.append(f"{item['key']} {line}")
        elif section in (5, 7) or (section in (2, 6) and re.search("捷径|易错|扣分|防坑|考法|警告|提醒", line)):
            bundle_b.append(f"{item['key']} {line}")
    # Inventory extra_materials/
    extras = sorted(p for p in ly.extra_dir.iterdir() if p.is_file() and not p.name.startswith(".")) if ly.extra_dir.exists() else []
    if extras:
        ex_block = "\n---\n## 外部补充资料（`extra_materials/`，务必融合进考情/真题统计）\n" + "\n".join(f"- `{p}`" for p in extras)
        bundle_a.append(ex_block)
        bundle_b.append(ex_block)

    out_a = ly.slices_dir / "summary_bundle_A_map.md"
    out_b = ly.slices_dir / "summary_bundle_B_exam.md"
    str_a = "\n\n".join(bundle_a) + "\n"
    str_b = "\n\n".join(bundle_b) + "\n"
    out_a.write_text(str_a, encoding="utf-8")
    out_b.write_text(str_b, encoding="utf-8")

    print(f"Total period notes size : {raw_total_chars:,} chars ({len(notes)} files)")
    print(f"Bundle A (Course Map)   : {len(str_a):,} chars ({len(str_a)/max(1,raw_total_chars)*100:.1f}%) -> {out_a}")
    print(f"Bundle B (Exam/Shortcuts): {len(str_b):,} chars ({len(str_b)/max(1,raw_total_chars)*100:.1f}%) -> {out_b}")


def chapter_items(items, chapter, periods):
    return [item for item in items if
            (item.get("chapter") in (chapter, "全课", "待定") if item["section"] == 5
             else item["key"] in periods)]


def cmd_slice_chapter(args: argparse.Namespace) -> None:
    """0-Token chapter packager & zero-loss Coverage Checklist generator for Step 5."""
    ly = CourseLayout(args.course_dir)
    ly.slices_dir.mkdir(parents=True, exist_ok=True)
    if not re.fullmatch(r"Ch\d{2,}", args.chapter):
        sys.exit("章节格式应为 Ch01")
    require_coverage(ly)
    items = build_index(ly)
    period_keys = {k.strip().replace(":", "_") for k in args.periods.split(",") if k.strip()}
    note_files = [str(ly.period_notes_dir / (k + NOTE_SUFFIX)) for k in sorted(period_keys)]
    if not note_files or any(not Path(n).is_file() for n in note_files):
        sys.exit("所选课次缺少底稿")
    boards = load_json(ly.frames_dir / "boards_manifest.json", {}) or {}
    board_imgs = [b["path"] for date, rows in boards.items() for b in rows
                  if f"{date}_p{b['period']:02d}" in period_keys]
    checklist_lines = [f"# {args.chapter} 核对清单", "条目注明来源，完整推导按需回查底稿。"]
    if args.is_first_chapter:
        checklist_lines.append("- [ ] 开篇总纲（考核、考试边界、课程主线，未确认项不得猜测）")
    selected = chapter_items(items, args.chapter, period_keys)
    for item in selected:
        checklist_lines.append(f"- [ ] {item['id']} {item['key']} {item['text']}")
    # Candidate assignments & PPT page dirs
    asgn_files = []
    for pat in (args.assignments.split(",") if args.assignments else []):
        pat = pat.strip()
        if not pat:
            continue
        for fp in sorted(ly.canvas_text.glob(f"*{pat}*")):
            asgn_files.append(str(fp))
    inline = ly.canvas_meta / "assignments_all.md"
    if inline.is_file():
        asgn_files.append(str(inline))
    ppt_dirs = []
    for tag in (args.ppt_tags.split(",") if args.ppt_tags else []):
        tag = tag.strip()
        pdir = ly.ppt_sheets_dir / tag / "_pages"
        if pdir.exists():
            ppt_dirs.append(str(pdir))

    checklist_lines.append("\n## 7. 配套作业题面与候选配图源")
    for af in asgn_files:
        checklist_lines.append(f"- [ ] 作业原题（按题号读取相关题目）：`{af}`")
    for pd in ppt_dirs:
        checklist_lines.append(f"- [ ] 高清 PPT 单页裁图源：`{pd}`")
    if board_imgs:
        checklist_lines.append(f"- [ ] 本章黑板截帧（共 {len(board_imgs)} 张）：" + ", ".join(f"`{Path(b).name}`" for b in board_imgs[:10]))

    ch_slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", args.chapter)
    cl_path = ly.slices_dir / f"{ch_slug}_checklist.md"
    mf_path = ly.slices_dir / f"{ch_slug}_manifest.json"
    if cl_path.exists():
        old = cl_path.read_text(encoding="utf-8")
        done = set(re.findall(r"^- \[x\] ([0-9a-f]{12}) ", old, re.M))
        checklist_lines = [line.replace("- [ ]", "- [x]", 1) if line[6:18] in done else line
                           for line in checklist_lines]
    cl_path.write_text("\n".join(checklist_lines) + "\n", encoding="utf-8")
    save_json_atomic(mf_path, {
        "chapter": args.chapter,
        "is_first_chapter": bool(args.is_first_chapter),
        "period_notes": note_files,
        "item_ids": [x["id"] for x in selected],
        "period_keys": sorted(period_keys),
        "assignments": asgn_files,
        "ppt_pages_dirs": ppt_dirs,
        "blackboard_images": board_imgs,
        "checklist_path": str(cl_path),
    })
    stale_path = ly.slices_dir / "stale_chapters.json"
    save_json_atomic(stale_path, [ch for ch in load_json(stale_path, []) if ch != args.chapter])
    print(f"Chapter manifest : {mf_path}")
    print(f"Coverage checklist: {cl_path} ({len(selected)} items)")


def cmd_check_chapter(args):
    ly = CourseLayout(args.course_dir)
    require_coverage(ly)
    if not re.fullmatch(r"Ch\d{2,}", args.chapter):
        sys.exit("章节格式应为 Ch01")
    manifest = load_json(ly.slices_dir / f"{args.chapter}_manifest.json", {})
    if not manifest or "item_ids" not in manifest:
        sys.exit("请先运行 slice-chapter")
    current = build_index(ly)
    expected = {x["id"] for x in chapter_items(current, args.chapter, manifest["period_keys"])}
    if expected != set(manifest["item_ids"]):
        sys.exit("材料已变更，请重新 slice-chapter 并核对增量")
    checklist = Path(manifest["checklist_path"]).read_text(encoding="utf-8")
    done = set(re.findall(r"^- \[[xX]\] ([a-f0-9]{12}) ", checklist, re.M))
    if expected - done or re.search(r"^- \[ \] ", checklist, re.M):
        sys.exit(f"尚有 {len(expected - done)} 条索引或其他清单项待核对")
    print("清单已核对。语义和公式仍以原始材料复核为准。")


def main() -> None:
    ap = argparse.ArgumentParser(description="0-Token coverage gate, schema slicer & chapter packager.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_b = sub.add_parser("build-period-bundle", help="Build exact minimal input manifests for Step 3 periods")
    p_b.add_argument("--course-dir", required=True)
    p_b.add_argument("--dates", nargs="*")
    p_b.add_argument("--period", type=int)
    p_b.add_argument("--pending", action="store_true")
    p_b.add_argument("--save", action="store_true")

    p_c = sub.add_parser("check-coverage", help="Run 0-Token §-paragraph coverage gate on period notes")
    p_c.add_argument("--course-dir", required=True)
    p_c.add_argument("--dates", nargs="*")
    p_i = sub.add_parser("index", help="Build local highlights.jsonl, including legacy notes")
    p_i.add_argument("--course-dir", required=True)
    p_check = sub.add_parser("check-chapter", help="Verify chapter checklist and detect stale inputs")
    p_check.add_argument("--course-dir", required=True)
    p_check.add_argument("--chapter", required=True)

    p_s = sub.add_parser("slice-summary", help="Slice period notes into lean Pack A & Pack B for Step 4")
    p_s.add_argument("--course-dir", required=True)

    p_ch = sub.add_parser("slice-chapter", help="Generate chapter input manifest & zero-loss Coverage Checklist for Step 5")
    p_ch.add_argument("--course-dir", required=True)
    p_ch.add_argument("--chapter", required=True, help="e.g. Ch01")
    p_ch.add_argument("--periods", required=True, help="Comma-separated keys, e.g. 2026-09-23_p11,2026-09-23_p12")
    p_ch.add_argument("--ppt-tags", default="", help="Comma-separated PPT sheet tags")
    p_ch.add_argument("--assignments", default="", help="Comma-separated assignment filename substrings")
    p_ch.add_argument("--is-first-chapter", action="store_true", help="Include mandatory Ch01 Course Overview front-matter items")

    p_d = sub.add_parser("refresh-dashboard", help="Rebuild DASHBOARD.md")
    p_d.add_argument("--course-dir", required=True)

    args = ap.parse_args()
    if args.cmd == "build-period-bundle":
        cmd_build_period_bundle(args)
    elif args.cmd == "check-coverage":
        cmd_check_coverage(args)
    elif args.cmd == "index":
        cmd_index(args)
    elif args.cmd == "check-chapter":
        cmd_check_chapter(args)
    elif args.cmd == "slice-summary":
        cmd_slice_summary(args)
    elif args.cmd == "slice-chapter":
        cmd_slice_chapter(args)
    elif args.cmd == "refresh-dashboard":
        p = render_dashboard(args.course_dir)
        print(f"Refreshed: {p}")


if __name__ == "__main__":
    main()
