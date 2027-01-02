#!/usr/bin/env python3
"""Zero-token quality gates, mechanical schema slicer, chapter packager, and dashboard refresher.
Subcommands:
  - build-period-bundle : exact minimal input manifest per period (with --pending/--save + auto PPT fallback!)
  - check-coverage      : 0-Token coverage & zero-loss anti-compression gate on period_notes/*.md (Step 3C)
  - index               : build local highlights.jsonl index (supports legacy notes)
  - check-chapter       : verify chapter checklist and detect stale inputs
  - slice-summary       : 0-Token mechanical schema slicer producing lean Pack A & Pack B for Step 4
  - slice-chapter       : 0-Token chapter packager + PPT skeleton extractor -> ChXX_checklist.md for Step 5
  - check-handout       : 0-Token Step 5.4 handout structural quality gate (size floor, dark blackboard photo
                          detector, Ch01 overview, balanced $$) run BEFORE PDF compilation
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
from _review import (  # noqa: E402
    NOTE_SUFFIX,
    coverage,
    evidence_rows,
    fingerprint,
    inspect_period,
    inventory,
    parse_sections,
    period_key,
)

MOJIBAKE_RE = re.compile(
    r"[\u00a1-\u00af\u00b2-\u00b6\u00b8-\u00d6\u00d8-\u00f6\u00f8-\u00ff"
    r"\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192\u02c6\u02dc"
    r"\u2020-\u2022\u2030\u2039\u203a\u2122]"
)


def is_text_garbled(txt: str) -> bool:
    """Detect BOTH PUA symbol encoding (PowerPoint/Word) AND legacy GBK-in-Latin1 CJK Type1 LaTeX Beamer mojibake."""
    if re.search(r"[\uf000-\uf8ff]", txt):
        return True
    compact = re.sub(r"\s+", "", txt)
    if len(compact) < 20:
        return False
    moji = len(MOJIBAKE_RE.findall(compact))
    return moji >= 6 and (moji / len(compact)) >= 0.08


def load_boards_manifest(ly: CourseLayout) -> dict:
    boards = ly.load_index(ly.frames_dir / "boards_manifest.json", {}) or {}
    if not boards and (ly.frames_dir / "weeks_1_10" / "boards_manifest.json").is_file():
        boards = ly.load_index(ly.frames_dir / "weeks_1_10" / "boards_manifest.json", {}) or {}
    return boards


def discover_ppt_catalog(ly: CourseLayout) -> list[dict]:
    """Discover all non-textbook slide decks on disk (works for both new pdf_index.json and legacy folders)."""
    from cache import restore
    restore(ly)
    pdf_index = ly.load_index(ly.ppt_sheets_dir / "pdf_index.json", []) or []
    catalog: list[dict] = []
    if pdf_index:
        for item in pdf_index:
            if item.get("skipped_textbook"):
                continue
            tag = item["tag"]
            txt_p = ly.canvas_text / (Path(item["name"]).stem + ".txt")
            sheets_dir = Path(item.get("sheets_dir") or (ly.ppt_sheets_dir / tag))
            mf_p = sheets_dir / "manifest.json"
            sheets = ly.load_index(mf_p, []) or []
            catalog.append({
                "tag": tag,
                "name": item["name"],
                "text_path": str(txt_p) if txt_p.exists() else None,
                "sheets_dir": str(sheets_dir),
                "sheets": sheets,
            })
        return catalog

    txts = sorted(ly.canvas_text.glob("*.txt")) if ly.canvas_text.exists() else []
    if ly.ppt_sheets_dir.exists():
        cn_nums = {
            0: "0", 1: "一", 2: "二", 3: "三", 4: "四", 5: "五",
            6: "六", 7: "七", 8: "八", 9: "九", 10: "十", 11: "十一", 12: "十二", 13: "十三",
        }
        for d in sorted(ly.ppt_sheets_dir.iterdir()):
            if not d.is_dir():
                continue
            mf_p = d / "manifest.json"
            sheets = ly.load_index(mf_p, []) or []
            if not sheets:
                pngs = sorted(p for p in d.glob("sheet_*.png"))
                sheets = [{"sheet": str(p), "pages": [], "has_garbled": True} for p in pngs]
            matched_txt = None
            tag_num = re.search(r"(\d+)", d.name)
            for tp in txts:
                if d.name.lower() in tp.stem.lower():
                    matched_txt = str(tp)
                    break
            if not matched_txt and tag_num:
                n = int(tag_num.group(1))
                cn_pat = f"|第?{cn_nums[n]}[章讲]" if n in cn_nums else ""
                for tp in txts:
                    if re.match(rf"^(?:第?0?{n}(?!\d)[章讲_\-\s\.]{cn_pat})", tp.stem):
                        matched_txt = str(tp)
                        break
            catalog.append({
                "tag": d.name,
                "name": d.name,
                "text_path": matched_txt,
                "sheets_dir": str(d),
                "sheets": sheets,
            })
    return catalog


def extract_ppt_skeleton_items(txt_path: Path) -> list[str]:
    """0-Token scanner extracting Definitions, Theorems, Lemmas, Properties & Examples from PPT .txt.
    Automatically detects legacy LaTeX Type1 CJK mojibake so Step 5 is explicitly warned to inspect 2x2 PNG sheets!
    """
    if not txt_path.exists():
        return []
    content = txt_path.read_text(encoding="utf-8", errors="ignore")
    chunks = re.split(r"(?:^|\n)--- \[P(\d+)\] ---\n", content)
    pat = re.compile(
        r"^((?:定义|定理|引理|命题|推论|性质|引例|例题?|注|思考|Theorem|Definition|Lemma|Proposition|Corollary|Property|Example|Remark)\s*[\d\.\-]*[：:\s].{2,80})",
        re.MULTILINE,
    )
    items: list[str] = []
    seen: set[str] = set()
    total_pages = 0
    garbled_pages = 0
    for i in range(1, len(chunks), 2):
        pno = int(chunks[i])
        body = chunks[i + 1]
        total_pages += 1
        if is_text_garbled(body):
            garbled_pages += 1
        for m in pat.finditer(body):
            line = re.sub(r"\s+", " ", m.group(1)).strip()
            norm = re.sub(r"[\s：:]+", "", line)[:28]
            if norm not in seen:
                seen.add(norm)
                items.append(f"[{txt_path.stem} P{pno:02d}] {line}")
    if total_pages > 0 and garbled_pages / total_pages >= 0.4 and not items:
        items.append(
            f"⚠️ [{txt_path.stem}] pdftotext 检测到 {garbled_pages}/{total_pages} 页为 LaTeX Type1 字体乱码（0-Token 无法纯文本抽骨架）；"
            f"必须逐张查看对应 2×2 标准拼图 `ppt_sheets/<tag>/sheet_*.png` 核对全部定义/定理/性质/例题！"
        )
    return items


def cmd_build_period_bundle(args: argparse.Namespace) -> None:
    """Output exact minimal inputs for 1 period (auto-falls back to candidate PPT text & 2x2 sheets if view-5 align skipped!)."""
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
    boards_all = load_boards_manifest(ly)
    extra_all = ly.load_index(ly.frames_dir / "extra_slides_manifest.json", {}) or {}
    align_all = load_json(ly.alignment_dir / "period_ppt_timeline.json", {}) or {}
    catalog = discover_ppt_catalog(ly)
    cat_by_tag = {it["tag"]: it for it in catalog}
    explicit_tags = [t.strip() for t in args.ppt_tags.split(",") if t.strip()] if args.ppt_tags else []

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

            # Resolve ONLY the PPT sheets & text slices covered in this period; fallback cleanly if unaligned
            ppt_sheets: list[str] = []
            ppt_text_refs: list[dict] = []
            if al.get("ppt_ranges"):
                for r in al["ppt_ranges"]:
                    tag, p0, p1 = r["tag"], r["p_start"], r["p_end"]
                    c_it = cat_by_tag.get(tag)
                    if c_it:
                        for item in c_it.get("sheets", []):
                            pages = item.get("pages", [])
                            if not pages or any(p0 <= pg <= p1 for pg in pages):
                                if args.garbled_only and not item.get("has_garbled", True):
                                    continue
                                if item["sheet"] not in ppt_sheets:
                                    ppt_sheets.append(item["sheet"])
                        if c_it.get("text_path"):
                            ppt_text_refs.append({"tag": tag, "text_path": c_it["text_path"], "p_start": p0, "p_end": p1})
            else:
                fallback_tags = explicit_tags if explicit_tags else [it["tag"] for it in catalog]
                for tag in fallback_tags:
                    c_it = cat_by_tag.get(tag)
                    if not c_it:
                        continue
                    if c_it.get("text_path"):
                        ppt_text_refs.append({"tag": tag, "text_path": c_it["text_path"], "p_start": None, "p_end": None})
                    for item in c_it.get("sheets", []):
                        if args.garbled_only and not item.get("has_garbled", True):
                            continue
                        if item["sheet"] not in ppt_sheets:
                            ppt_sheets.append(item["sheet"])

            # Materialize actual page slices when aligned, so agents cannot accidentally reread the whole deck.
            if args.save and ppt_text_refs and all(ref.get("p_start") is not None for ref in ppt_text_refs):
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
                "existing_bytes": out_note.stat().st_size if out_note.exists() else 0,
                "cleaned_chars": v.get("chars", 0),
                "issues": issues,
                "digest": v.get("digest"),
                "assignments": str(ly.canvas_meta / "assignments_all.md") if (ly.canvas_meta / "assignments_all.md").is_file() else None,
                "output_note_path": str(out_note),
                "cleaned_transcript": v["cleanedPath"],
                "para_count": v.get("paraCount", 0),
                "one_line_ppt_hint": al.get(
                    "one_line_hint",
                    "未运行 view-5 对齐（已自动回填候选 PPT 文本与标准 2×2 拼图；严禁自行压缩成 >4 页糊图！）",
                ),
                "ppt_sheets_visual": ppt_sheets,
                "ppt_text_refs": ppt_text_refs,
                "blackboard_images": p_boards,
                "extra_screen_sheets": p_extra,
            })

    if args.save:
        ly.slices_dir.mkdir(parents=True, exist_ok=True)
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
        for section in (1, 2, 3, 4, 6, 7):
            for line in secs.get(section, "").splitlines():
                line = line.strip()
                if not line or re.match(r"^(本节无|本节未|无$|[-*] 无$)", line):
                    continue
                if line.startswith(("- [", "* [")) or re.match(r"^(?:### |[-*] |[0-9]+[.、] |\|[^-:])", line):
                    if section in (3, 4, 6) and not re.match(r"^(### |[-*] (?:\[|\*\*例))", line):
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
    """0-Token chapter packager + PPT Skeleton extractor & zero-loss Coverage Checklist generator for Step 5."""
    ly = CourseLayout(args.course_dir)
    ly.slices_dir.mkdir(parents=True, exist_ok=True)
    if not re.fullmatch(r"Ch\d{2,}", args.chapter):
        sys.exit("章节格式应为 Ch01")
    require_coverage(ly)
    items = build_index(ly)
    entries, _ = inventory(ly)
    chars_by_key = {period_key(v): int(v.get("chars", 0)) for v in entries}

    period_keys = {k.strip().replace(":", "_") for k in args.periods.split(",") if k.strip()}
    note_files = [str(ly.period_notes_dir / (k + NOTE_SUFFIX)) for k in sorted(period_keys)]
    if not note_files or any(not Path(n).is_file() for n in note_files):
        sys.exit("所选课次缺少底稿")

    thin_notes = []
    for k, nf in zip(sorted(period_keys), note_files):
        nb = Path(nf).stat().st_size
        if chars_by_key.get(k, 0) >= 4500 and nb < 12000:
            thin_notes.append(f"{Path(nf).name} ({nb/1024:.1f}KB)")

    boards = load_boards_manifest(ly)
    board_imgs = [b["path"] for date, rows in boards.items() for b in rows
                  if f"{date}_p{b['period']:02d}" in period_keys]
    catalog = discover_ppt_catalog(ly)
    cat_by_tag = {it["tag"]: it for it in catalog}

    checklist_lines = [f"# {args.chapter} 核对清单", "条目注明来源，写讲义须以【PPT 完整骨架 + 单节底稿】双轨锚定，完整推导按需回查底稿。"]
    if thin_notes:
        checklist_lines.append(
            f"> [!WARNING] 检测到偏瘦底稿：{', '.join(thin_notes)}，写讲义前请优先重提或逐页对照原 PPT 补全定义/定理/例题！"
        )
    if args.is_first_chapter:
        checklist_lines.append("- [ ] 开篇总纲（考核方式与成绩构成、考试定位与边界、全学期主线；未确认项不得猜测）")

    # Auto-scan PPT skeleton (definitions/theorems/properties/examples or Type1 mojibake warning)
    ppt_dirs, ppt_txt_files, ppt_skeleton = [], [], []
    for tag in (args.ppt_tags.split(",") if args.ppt_tags else []):
        tag = tag.strip()
        if not tag:
            continue
        pdir = ly.ppt_sheets_dir / tag / "_pages"
        if pdir.exists():
            ppt_dirs.append(str(pdir))
        c_it = cat_by_tag.get(tag)
        if c_it and c_it.get("text_path"):
            tp = Path(c_it["text_path"])
            ppt_txt_files.append(str(tp))
            ppt_skeleton.extend(extract_ppt_skeleton_items(tp))
    for pat in (args.ppt_texts.split(",") if args.ppt_texts else []):
        pat = pat.strip()
        if not pat:
            continue
        for tp in sorted(ly.canvas_text.glob(f"*{pat}*.txt")):
            if str(tp) not in ppt_txt_files:
                ppt_txt_files.append(str(tp))
                ppt_skeleton.extend(extract_ppt_skeleton_items(tp))

    if ppt_skeleton:
        checklist_lines.append(f"\n## 0.5 本章 PPT 完整知识骨架（0-Token 自动扫描，共 {len(ppt_skeleton)} 项）")
        for sk in ppt_skeleton:
            checklist_lines.append(f"- [ ] {sk}")

    selected = chapter_items(items, args.chapter, period_keys)
    checklist_lines.append(f"\n## 1. 本章单节底稿与考情索引（共 {len(selected)} 条）")
    for item in selected:
        checklist_lines.append(f"- [ ] {item['id']} {item['key']} {item['text']}")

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

    checklist_lines.append("\n## 7. 配套 PPT 原文、作业题面与候选配图源")
    for tp in ppt_txt_files:
        checklist_lines.append(f"- [ ] 完整 PPT 文本骨架：`{tp}`")
    for af in asgn_files:
        checklist_lines.append(f"- [ ] 作业原题（按题号读取相关题目）：`{af}`")
    for pd in ppt_dirs:
        checklist_lines.append(f"- [ ] 高清 PPT 单页裁图源（仅裁白底矢量图/框图/表格）：`{pd}`")
    if board_imgs:
        checklist_lines.append(
            f"- [ ] 本章黑板截帧（共 {len(board_imgs)} 张，仅用于核对并转写清晰 LaTeX，禁止把黑底粉笔照直接贴进讲义）："
            + ", ".join(f"`{Path(b).name}`" for b in board_imgs[:10])
        )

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
        "thin_notes_warning": thin_notes,
        "item_ids": [x["id"] for x in selected],
        "period_keys": sorted(period_keys),
        "ppt_text_files": ppt_txt_files,
        "ppt_skeleton_count": len(ppt_skeleton),
        "assignments": asgn_files,
        "ppt_pages_dirs": ppt_dirs,
        "blackboard_images": board_imgs,
        "checklist_path": str(cl_path),
    })
    stale_path = ly.slices_dir / "stale_chapters.json"
    save_json_atomic(stale_path, [ch for ch in load_json(stale_path, []) if ch != args.chapter])
    print(f"Chapter manifest  : {mf_path}")
    print(f"Coverage checklist: {cl_path} ({len(selected)} index items, {len(ppt_skeleton)} PPT skeleton items)")


def cmd_check_chapter(args):
    ly = CourseLayout(args.course_dir)
    require_coverage(ly)
    if not re.fullmatch(r"Ch\d{2,}", args.chapter):
        sys.exit("章节格式应为 Ch01")
    manifest = ly.load_index(ly.slices_dir / f"{args.chapter}_manifest.json", {})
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


def cmd_check_handout(args: argparse.Namespace) -> None:
    """0-Token Step 5.4 Handout Structural Quality Gate (run BEFORE PDF compilation!)."""
    try:
        from PIL import Image, ImageStat
    except ImportError:
        Image = None

    md_fp = Path(args.markdown).expanduser().resolve()
    if not md_fp.exists():
        sys.exit(f"ERROR: file not found: {md_fp}")
    txt = md_fp.read_text(encoding="utf-8")
    size_bytes = len(txt.encode("utf-8"))
    lines = txt.splitlines()
    h2_list = [l[3:].strip() for l in lines if l.startswith("## ")]
    h3_list = [l[4:].strip() for l in lines if l.startswith("### ")]
    ex_headers = [l for l in lines if re.match(r"^####\s+(例\s*\d|例题|Example\s*\d)", l, re.I)]
    display_math = len(re.findall(r"(?<!\\)\$\$", txt)) // 2

    errors: list[str] = []
    warnings: list[str] = []

    min_kb = max(18, args.periods_count * 4.5)
    if size_bytes < min_kb * 1024:
        errors.append(
            f"HANDOUT TOO THIN ({size_bytes/1024:.1f} KB for {args.periods_count} periods; expected >={min_kb:.0f} KB): "
            f"likely over-compressed or missing formal definitions/theorems/properties/examples from PPT!"
        )

    if args.is_first_chapter:
        first_chunk = "\n".join(lines[:90])
        if not re.search(r"(课程全景|备考总纲|考核方式|成绩构成|考试定位)", first_chunk):
            errors.append("Ch01 missing mandatory top front-matter section `## 课程全景与备考总纲` (grading policy + exam positioning + roadmap).")

    for h2 in h2_list:
        if re.search(r"(讲练补充|杂项|其他补充|零散补充)", h2):
            warnings.append(f"Junk-drawer section detected (`## {h2}`): integrate examples, theorems & tables directly into their logical knowledge modules!")
    if len(h2_list) >= 8 and size_bytes < 32000:
        warnings.append(f"Too many tiny ## sections ({len(h2_list)} sections in only {size_bytes/1024:.1f} KB -> ~{size_bytes/1024/len(h2_list):.1f} KB/section). Group into 3-6 coherent knowledge modules with progressive ### subsections!")
    if not re.search(r"速查卡|[35]\s*分钟速查", "\n".join(h2_list)):
        warnings.append("Missing end-of-chapter `考前 3 分钟速查卡与勘误溯源` section.")
    if len(ex_headers) == 0:
        warnings.append("No `#### 例 N（...）` worked example headers found (PDF compiler renders `#### 例 N` with crisp textbook \\exheader rules!).")

    base_dir = md_fp.parent
    imgs = re.findall(r'<img\s+[^>]*src="([^"]+)"', txt) + re.findall(r"!\[[^\]]*\]\(([^)]+)\)", txt)
    dark_imgs = []
    for rel in imgs:
        if rel.startswith("http"):
            continue
        p = (base_dir / rel).resolve()
        if not p.exists():
            errors.append(f"Missing embedded image: {rel}")
            continue
        if Image is not None:
            try:
                with Image.open(p).convert("L") as im:
                    mean_lum = ImageStat.Stat(im).mean[0]
                if mean_lum < 105:
                    dark_imgs.append(f"{rel} (mean_lum={mean_lum:.0f})")
            except Exception:
                pass
    if dark_imgs:
        warnings.append(
            f"Dark/blackboard photo(s) embedded directly in white academic PDF: {', '.join(dark_imgs)}. "
            f"Prefer transcribing blackboard equations cleanly into LaTeX and embedding crisp light-background PPT/textbook diagrams!"
        )

    raw_dd = len(re.findall(r"(?<!\\)\$\$", txt))
    if raw_dd % 2 != 0:
        errors.append(f"Unbalanced $$ display math delimiters (count={raw_dd})")

    bad_glyphs = sorted(set(re.findall(r"[🔴🟢🟡🟠🔵🟣⚫⚪⚠️✅❌★☆⭐🔥📌💡🎯]", txt)))
    if bad_glyphs:
        warnings.append(
            f"Noto Serif CJK unsupported emoji/symbol glyphs found ({''.join(bad_glyphs)}): "
            f"render as empty tofu boxes in XeLaTeX PDF; replace with plain CJK labels (e.g. 【红·必考】/高/极高)."
        )
    if r"\mathscr" in txt:
        warnings.append(r"`\mathscr` detected: prefer `\mathcal` to avoid missing script font warnings in default XeLaTeX template.")

    result = {
        "file": str(md_fp),
        "passed": len(errors) == 0,
        "size_kb": round(size_bytes / 1024, 1),
        "lines": len(lines),
        "h2_sections": len(h2_list),
        "h3_subsections": len(h3_list),
        "worked_example_headers": len(ex_headers),
        "display_math_blocks": display_math,
        "embedded_images": len(imgs),
        "errors": errors,
        "warnings": warnings,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if errors:
        sys.exit(1)


def main() -> None:
    ap = argparse.ArgumentParser(description="0-Token quality gates, schema slicer & chapter packager.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_b = sub.add_parser("build-period-bundle", help="Build exact minimal input manifests for Step 3 periods")
    p_b.add_argument("--course-dir", required=True)
    p_b.add_argument("--dates", nargs="*")
    p_b.add_argument("--period", type=int)
    p_b.add_argument("--pending", action="store_true")
    p_b.add_argument("--save", action="store_true")
    p_b.add_argument("--ppt-tags", default="", help="Optional comma-separated PPT tags when view-5 align wasn't run")
    p_b.add_argument("--garbled-only", action="store_true", help="Low-quota mode: list only PUA/mojibake PPT sheets")

    p_c = sub.add_parser("check-coverage", help="Run 0-Token coverage & anti-over-compression gate on period notes")
    p_c.add_argument("--course-dir", required=True)
    p_c.add_argument("--dates", nargs="*")

    p_i = sub.add_parser("index", help="Build local highlights.jsonl, including legacy notes")
    p_i.add_argument("--course-dir", required=True)

    p_check = sub.add_parser("check-chapter", help="Verify chapter checklist and detect stale inputs")
    p_check.add_argument("--course-dir", required=True)
    p_check.add_argument("--chapter", required=True)

    p_s = sub.add_parser("slice-summary", help="Slice period notes into lean Pack A & Pack B for Step 4")
    p_s.add_argument("--course-dir", required=True)

    p_ch = sub.add_parser("slice-chapter", help="Generate chapter manifest & PPT-skeleton Coverage Checklist for Step 5")
    p_ch.add_argument("--course-dir", required=True)
    p_ch.add_argument("--chapter", required=True, help="e.g. Ch01")
    p_ch.add_argument("--periods", required=True, help="Comma-separated keys, e.g. 2026-09-23_p11,2026-09-23_p12")
    p_ch.add_argument("--ppt-tags", default="", help="Comma-separated PPT sheet tags")
    p_ch.add_argument("--ppt-texts", default="", help="Optional comma-separated canvas_text filename substrings")
    p_ch.add_argument("--assignments", default="", help="Comma-separated assignment filename substrings")
    p_ch.add_argument("--is-first-chapter", action="store_true", help="Include mandatory Ch01 Course Overview front-matter items")

    p_h = sub.add_parser("check-handout", help="Run 0-Token Step 5.4 structural quality gate on a chapter Markdown handout")
    p_h.add_argument("markdown", help="Path to chapter Markdown file")
    p_h.add_argument("--periods-count", type=int, default=6, help="Number of lecture periods covered by this chapter")
    p_h.add_argument("--is-first-chapter", action="store_true")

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
    elif args.cmd == "check-handout":
        cmd_check_handout(args)
    elif args.cmd == "refresh-dashboard":
        p = render_dashboard(args.course_dir)
        print(f"Refreshed: {p}")


if __name__ == "__main__":
    main()
