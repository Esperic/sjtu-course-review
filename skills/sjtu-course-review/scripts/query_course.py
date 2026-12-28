#!/usr/bin/env python3
"""Step 7: Zero-token local search & provenance lookup across transcripts, notes, and summaries.
Supports:
  - Plain keyword or regex search across raw/cleaned transcripts, period notes, summaries, and canvas_text
  - Roll-call / cold-call context audit mode (--roll-call)
  - Exact [date, period, MM:SS] provenance + clickable paths
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import CourseLayout  # noqa: E402

ROLL_CALL_RE = re.compile(
    r"(在吗|在不在|来了吗|没来|也不在|都不在|请坐|哪位同学|找一个同学|叫一个同学|找个同学|叫个同学|随机|点个名|点名|看一下名单)"
)


def search_files(files: list[Path], pat: re.Pattern, context_lines: int, max_hits: int) -> list[dict]:
    hits = []
    for fp in files:
        lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
        hdr = lines[0] if lines else fp.name
        order = range(len(lines)-1, -1, -1) if fp.suffix == ".jsonl" else range(len(lines))
        for i in order:
            line = lines[i]
            if fp.suffix == ".jsonl":
                item = json.loads(line)
                line = item["key"] + " " + item["text"]
            m = pat.findall(line)
            if not m:
                continue
            lo = max(0, i - context_lines)
            hi = min(len(lines), i + context_lines + 1)
            ctx = "\n    ".join(l.strip() for l in lines[lo:hi] if l.strip())
            if fp.suffix == ".jsonl":
                ctx = line
            hits.append({
                "file": str(fp),
                "name": fp.name,
                "header": hdr[:100],
                "line": i + 1,
                "matches": list(dict.fromkeys(str(x) for x in m))[:5],
                "context": ctx[:420],
            })
            if len(hits) >= max_hits:
                return hits
    return hits


def main() -> None:
    ap = argparse.ArgumentParser(description="0-Token local search across course transcripts & notes.")
    ap.add_argument("--course-dir", required=True)
    ap.add_argument("-q", "--query", help="Plain keyword (or pipe-separated keywords)")
    ap.add_argument("-r", "--regex", help="Raw regex pattern (ideal for Chinese ASR homophone search)")
    ap.add_argument("--roll-call", action="store_true", help="List all classroom roll-call / cold-call moments")
    ap.add_argument(
        "--scope",
        choices=["index", "all", "raw", "cleaned", "notes", "summary", "canvas"],
        default="cleaned",
        help="Which corpus to search (default: cleaned transcripts)",
    )
    ap.add_argument("-C", "--context", type=int, default=1, help="Context lines around each match")
    ap.add_argument("--limit", type=int, default=40, help="Max results to display")
    args = ap.parse_args()

    ly = CourseLayout(args.course_dir)
    if args.roll_call:
        pat = ROLL_CALL_RE
        scope = "raw" if args.scope == "cleaned" else args.scope
    elif args.regex:
        pat = re.compile(args.regex, re.IGNORECASE)
        scope = args.scope
    elif args.query:
        parts = [re.escape(p.strip()) for p in args.query.split("|") if p.strip()]
        pat = re.compile("|".join(parts), re.IGNORECASE)
        scope = args.scope
    else:
        ap.error("Provide --query, --regex, or --roll-call")
        return

    files: list[Path] = []
    idx = ly.slices_dir / "highlights.jsonl"
    if scope in ("index", "all") and idx.exists():
        files.append(idx)
    elif scope == "index":
        ap.error("先运行 audit index")
    if scope in ("raw", "all") and ly.raw_transcripts.exists():
        files.extend(sorted(ly.raw_transcripts.glob("*.txt")))
    if scope in ("cleaned", "all") and ly.cleaned_dir.exists():
        files.extend(sorted(ly.cleaned_dir.glob("*.md")))
    if scope in ("notes", "all") and ly.period_notes_dir.exists():
        files.extend(sorted(ly.period_notes_dir.glob("*.md")))
    if scope in ("summary", "all") and ly.summary_dir.exists():
        files.extend(sorted(ly.summary_dir.glob("*.md")))
    if scope in ("canvas", "all") and ly.canvas_text.exists():
        files.extend(sorted(ly.canvas_text.glob("*.*")))

    if args.limit < 1:
        ap.error("--limit 至少为 1")
    files = [p for p in files if p.is_file()]
    hits = search_files(files, pat, args.context, args.limit+1)
    if len(hits) > args.limit:
        print("结果已截断，请缩小查询或增加 --limit")
        hits = hits[:args.limit]
    print(f"Found {len(hits)} hit(s) across {len(files)} file(s) (scope={scope}):\n")
    for idx, h in enumerate(hits, 1):
        print(f"[{idx}] {h['name']}:L{h['line']} | hits={h['matches']}")
        print(f"    {Path(h['file']).resolve().as_uri()}#L{h['line']}")
        print(f"    {h['context']}\n")


if __name__ == "__main__":
    main()
