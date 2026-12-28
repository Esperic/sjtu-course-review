"""Local evidence, legacy note handling and semester-wide coverage checks."""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from pathlib import Path

from _common import CourseLayout, load_json

KINDS = {"必考", "可能考", "低概率", "不考", "掌握要求", "考法", "易错", "捷径", "政策", "作业", "教学重点", "推断", "待核", "排除"}
FIELD = re.compile(r"^##[ \t]+(.+)$", re.M)
LEGACY = (
    (6, "助教习题|关联.*作业|习题课解答"),
    (4, "黑板|板书"),
    (5, "考试|考点|教学范围|授课范围|授课边界|政策"),
    (2, "口头|捷径|技巧|辨析|通俗"),
    (1, "总览|时间线|脉络|逐模块"),
    (7, "勘误|排版|错别字校准"),
    (3, "例题|实例|算例|定理"),
)
NOTE_SUFFIX = "_lossless.md"


def period_key(v):
    return f"{v['date']}_p{v['period']:02d}"


def parse_sections(text):
    sections, unknown = {}, []
    heads = list(FIELD.finditer(text))
    for i, h in enumerate(heads):
        title = h[1].strip()
        n = re.match(r"([1-7])[.、．\s]", title)
        num = int(n[1]) if n else next((j for j, pat in LEGACY if re.search(pat, title)), None)
        body = text[h.end():heads[i+1].start() if i+1 < len(heads) else None].strip()
        if num is None:
            unknown.append(title)
        elif body:
            sections[num] = (sections.get(num, "") + "\n" + body).strip()
    return sections, unknown


def extract_timeline_spans(text):
    """Extract (start, end) paragraph spans from timestamped timeline lines."""
    spans = []
    for line in text.splitlines():
        match = re.search(r"\[§(\d{1,3})(?:\s*[-–~—至]\s*§?(\d{1,3}))?\s+\d+:\d{2}\]", line)
        if match and len(re.sub(r"\[.*?\]|[\W_\d]", "", line)) >= 4:
            start, end = int(match[1]), int(match[2] or match[1])
            if 1 <= start <= end <= start + 80:
                spans.append((start, end))
    return spans


def covered(text):
    """Only timestamped timeline entries with an actual explanation count."""
    result = set()
    for start, end in extract_timeline_spans(text):
        if end < start + 8:
            result.update(range(start, end + 1))
    return result


def evidence_rows(section):
    for line in section.splitlines():
        if line.strip().startswith("|"):
            fields = [s.strip().strip("`") for s in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
            if fields and re.fullmatch(r"C\d+|§\d+", fields[0]):
                yield fields


def normalize(text):
    return re.sub(r"[\W_]+", "", text)


def validate_evidence(v, section):
    candidates = {c["id"]: c for c in v.get("candidates", [])}
    transcript = Path(v.get("cleanedPath", ""))
    paragraphs = {}
    if transcript.is_file():
        for line in transcript.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\[§(\d+) \d+:\d+\] (.*)", line)
            if m:
                paragraphs[int(m[1])] = m[2]
    seen, issues = set(), []
    for fields in evidence_rows(section):
        ref = fields[0]
        if len(fields) != 7 or not all(fields):
            issues.append(f"{ref} 必须有七个非空字段")
            continue
        _, chapter, topic, kind, priority, quote, claim = fields
        c = candidates.get(ref)
        if not c and not ref.startswith("§"):
            issues.append(f"{ref} 候选编号已失效")
            continue
        if kind not in KINDS or priority not in {"高", "中", "低", "-"} or not re.fullmatch(r"Ch\d{2,}|全课|待定|-", chapter):
            issues.append(f"{ref} 分类、优先级或章节无效")
            continue
        if kind != "排除" and chapter == "-":
            issues.append(f"{ref} 缺少适用章节")
            continue
        paragraph = c["para"] if c else int(ref[1:])
        t = paragraphs.get(paragraph, "")
        if c:
            t = c["snippet"]
        q = normalize(quote)
        if len(q) < 2 or q not in normalize(t) or (c and normalize(c["word"]) not in q):
            issues.append(f"{ref} 引文与清洗字幕不符")
            continue
        if kind not in {"必考", "不考", "排除", "待核"} and re.search(r"(?<![非不])必考|明确不考|(?<!不)一定考", claim):
            issues.append(f"{ref} 结论与分类冲突")
            continue
        if kind in {"必考", "不考"}:
            hard = r"必考|一定(?:会|要)?考|肯定(?:会|要)?考|肯定是必考|一定会出" if kind == "必考" else r"不考(?!虑)|不会(?:去)?考(?!虑)|不在考试范围|不出这|不会出这"
            doubtful = r"可能|一般|不太|未必|不一定|不是|未确定|不保证|不见得|不必考|会不会|考不考|如果|假如|去年|往年|历届|不排除"
            # Check preceding qualifiers even when the quote itself omitted them.
            full = normalize(t)
            pos = full.index(q)
            context = full[max(0,pos-6):pos+len(q)]
            if (not re.search(hard, quote) or re.search(doubtful, context) or
                    re.search(r"不考虑|不一定|并非|不可能|不肯定|不就是|不算|不说|不代表|不能说|是否|不是说", context)
                    or (kind == "必考" and re.search("不考|不必考|不会考", quote))
                    or (kind == "不考" and re.search("必考|不会不考|并非不考", quote))):
                issues.append(f"{ref} 强结论缺乏明确证据，复核限定词")
                continue
        seen.add(ref)
    missing = sorted(candidates.keys() - seen)
    if missing:
        issues.append("未核候选 " + " ".join(missing))
    return issues, len(candidates.keys() & seen)


def inspect_period(ly, key, v, boards, alignment, extras):
    path = ly.period_notes_dir / (key + NOTE_SUFFIX)
    if not path.is_file():
        return ["缺少底稿"], 0
    text = path.read_text(encoding="utf-8")
    secs, unknown = parse_sections(text)
    issues = []
    if unknown:
        issues.append("未识别标题 " + " / ".join(unknown))
    missing = set(range(1, 8)) - secs.keys()
    if missing:
        issues.append("旧格式或缺板块 " + ",".join(map(str, sorted(missing))))
    meta = v.get("paraMeta")
    if not meta or not Path(v.get("cleanedPath", "")).is_file() or "candidates" not in v or not v.get("digest"):
        issues.append("字幕或索引缺失/过旧，重新 preprocess")
    elif v.get("digest") and v["digest"] not in text.split("## ", 1)[0]:
        issues.append("底稿未核对本版字幕摘要值")
    if meta and Path(v.get("cleanedPath", "")).is_file() and v.get("digest"):
        if not same_text(Path(v["cleanedPath"]), v["digest"]):
            issues.append("清洗字幕变化，请重新 preprocess")
    if meta:
        expected = {p["id"] for p in meta if not p.get("noise")}
        ids = covered(secs.get(1, ""))
        if not ids or expected - ids:
            issues.append("时间线缺失 " + " ".join(f"§{i:02d}" for i in sorted(expected - ids)))
        if ids - {p["id"] for p in meta}:
            issues.append("时间线段号越界")
    for line in secs.get(5, "").splitlines():
        if line.strip() and "无候选" not in line and not re.match(r"^\s*\|\s*(?:编号|来源|[-:]|C\d+|§\d+)", line):
            issues.append("考试表存在无法解析的行")
            break
    if not list(evidence_rows(secs.get(5, ""))) and "无候选" not in secs.get(5, ""):
        issues.append("考试表无可解析记录")
    for section in (1, 2, 3, 4, 6, 7):
        body = secs.get(section, "")
        in_math = False
        for line in body.splitlines():
            s = line.strip()
            if s.startswith("$$"):
                if s == "$$" or s.count("$$") == 1:
                    in_math = not in_math
                continue
            if in_math or not s:
                continue
            if not (
                line.startswith(("- [", "- ", "* ", "### ", "#### ", "> ", "|", "本节无", "本节未", " ", "\t"))
                or re.match(r"^\d+[\.、]\s+", line)
            ):
                issues.append(f"板块 {section} 存在未格式化行，请用 - [标签]/列表/小标题/公式块/表格或缩进续行")
                break
    # Zero-loss anti-over-compression quality gates (enforced on real >=4,500-char lectures)
    cleaned_chars = int(v.get("chars", 0))
    if not cleaned_chars and Path(v.get("cleanedPath", "")).is_file():
        cleaned_chars = len(Path(v["cleanedPath"]).read_text(encoding="utf-8", errors="ignore"))
    if cleaned_chars >= 4500:
        note_bytes = len(text.encode("utf-8"))
        note_lines = len(text.splitlines())
        min_bytes = min(12000, int(cleaned_chars * 0.95))
        if note_bytes < min_bytes or note_lines < 110:
            issues.append(
                f"底稿过薄({note_bytes/1024:.1f}KB/{note_lines}行 < {min_bytes/1024:.1f}KB/110行)，"
                f"疑似过度压缩，须按1节=1独立Worker补全定义、公式推导与口头细节"
            )
        spans = extract_timeline_spans(secs.get(1, ""))
        if spans:
            wide = [(a, b) for a, b in spans if (b - a + 1) > 6]
            avg_span = sum(b - a + 1 for a, b in spans) / len(spans)
            if len(wide) >= 2 or avg_span > 5.5:
                issues.append(
                    f"段落跨度过粗({len(wide)}条>6段,均值{avg_span:.1f})，须按逻辑块拆细(每条<=5段)并补全推导"
                )
        if boards:
            sec4 = secs.get(4, "")
            math_tokens = len(re.findall(r"\$[^$]+\$|\\\(|\\\[|\\\\", sec4))
            if math_tokens < 2 and len(sec4) < 500:
                issues.append(
                    f"板书未转写公式({len(boards)}张图但板块4仅{len(sec4)}字/{math_tokens}个公式)，"
                    f"禁止只写文件名，须逐版转写粉笔推导为LaTeX"
                )
    errors, reviewed = validate_evidence(v, secs.get(5, ""))
    issues.extend(errors)
    for p in alignment.get("high_dwell_pages", []):
        if not any(int(a) <= p["page"] <= int(b or a) for a,b in re.findall(r"P(\d+)(?:[-–~]P?(\d+))?", secs.get(1, ""))):
            issues.append(f"未引用 {p['tag']}:P{p['page']:02d}")
    for image in boards + extras:
        if Path(image).name not in secs.get(4, "") + secs.get(6, ""):
            issues.append("未引用 " + Path(image).name)
    return issues, reviewed


def inventory(ly: CourseLayout, dates=None):
    """Compare independent inventories. Never equate absent index entries with success."""
    weeks = ly.load_index(ly.weeks_index_path, {}) or {}
    vids = {}
    for date, items in weeks.items():
        if not dates or date in dates:
            for v in items:
                vids.setdefault(date, []).append(dict(v, date=date))
    entries = [v for items in vids.values() for v in items]
    keys = Counter(period_key(v) for v in entries)
    ids = {str(v.get("videoId")) for v in entries}
    problems = ["重复课次 " + k for k,n in keys.items() if n > 1]
    if not entries:
        problems.append("所选范围没有课次索引")
    for d in set(dates or []) - vids.keys():
        problems.append("缺日期 " + d)
    raw_ids = set()
    for fp in ly.raw_transcripts.glob("*.txt"):
        if dates and not any(d in fp.name for d in dates):
            continue
        with fp.open(encoding="utf-8", errors="ignore") as f:
            m = re.search(r"录像\s*ID[：:]\s*(\d+)", f.read(400)) or re.search(r"-(\d+)\.txt$", fp.name)
        if not m:
            problems.append("无法识别录像 " + fp.name)
            continue
        raw_ids.add(m[1])
        if m[1] not in ids:
            problems.append("未索引录像 " + m[1])
    for vid in sorted(ids - raw_ids):
        problems.append("缺原始字幕 " + vid)
    for v in entries:
        if v.get("rawName"):
            raw = ly.raw_transcripts / v["rawName"]
            if raw.is_file() and not same_text(raw, v.get("rawDigest")):
                problems.append("字幕已变更 " + period_key(v))
    for v in load_json(ly.canvas_meta / "classroom_videos.json", []) or []:
        if (not dates or str(v.get("start"))[:10] in dates) and str(v["id"]) not in raw_ids:
            problems.append(f"缺录像字幕 {v['id']}")
    for p in sorted(ly.period_notes_dir.glob("*_p*" + NOTE_SUFFIX)):
        if (not dates or p.name[:10] in dates) and p.name[:-len(NOTE_SUFFIX)] not in keys:
            problems.append("未索引底稿 " + p.name)
    return entries, problems


def same_text(path, digest):
    data = path.read_bytes()
    lf = data.replace(b"\r\n", b"\n")
    # Accept pre-migration byte digests as well as normalized text.
    return any(fingerprint(version) == digest for version in (data, lf, lf.replace(b"\n", b"\r\n")))


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()[:12]


def coverage(ly, dates=None):
    entries, problems = inventory(ly, dates)
    boards = ly.load_index(ly.frames_dir / "boards_manifest.json", {}) or {}
    if not boards and (ly.frames_dir / "weeks_1_10" / "boards_manifest.json").is_file():
        boards = ly.load_index(ly.frames_dir / "weeks_1_10" / "boards_manifest.json", {}) or {}
    align = load_json(ly.alignment_dir / "period_ppt_timeline.json", {}) or {}
    extras = ly.load_index(ly.frames_dir / "extra_slides_manifest.json", {}) or {}
    report = dict(checked=0, passed=0, needs_patch=[], missing_notes=[], inventory_issues=problems,
                  candidates=0, reviewed=0)
    for v in entries:
        key = period_key(v)
        report["candidates"] += len(v.get("candidates", []))
        path = ly.period_notes_dir / (key + NOTE_SUFFIX)
        if not path.is_file():
            report["missing_notes"].append(key)
            continue
        report["checked"] += 1
        imgs = [b["path"] for b in boards.get(v["date"], []) if b.get("period") == v["period"]]
        issues, count = inspect_period(ly, key, v, imgs, align.get(key, {}), extras.get(key, []))
        report["reviewed"] += count
        if issues:
            report["needs_patch"].append(dict(key=key, issues=issues))
        else:
            report["passed"] += 1
    report["ok"] = not (report["needs_patch"] or report["missing_notes"] or problems)
    return report
