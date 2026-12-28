#!/usr/bin/env python3
"""Step 1: Zero-token lossless local preprocessing for sjtu-course-review.
1. Lossless DOCX extraction (paragraphs + tables + OMML <m:oMath> -> LaTeX + embedded media images)
2. PDF page-by-page pdftotext + smart PUA/formula/diagram detection -> 2x2 PNG sheets (auto-skipping huge >250p textbooks)
3. Per-period transcript cleaning with short progress IDs [§01 MM:SS] + chatter/silence tagging
4. Traceable exam candidates with short context windows
5. Extra materials (.pdf/.docx) auto-extraction + weeks_index.json + DASHBOARD.md refresh
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
try:
    from PIL import Image, ImageDraw, ImageStat
except ImportError:
    Image = None  # Transcript, DOCX and PDF text extraction still work.

from _review import fingerprint

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _platform import safe_name
from _common import (  # noqa: E402
    CourseLayout,
    load_json,
    render_dashboard,
    save_json_atomic,
)

M_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

SEG_RE = re.compile(
    r"^\[(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?[–-](\d{2}):(\d{2}):(\d{2})(?:\.\d+)?\]\s*(.+)$"
)

# Recall-oriented triggers only. A match alone is never an exam verdict.
TIGHT_EXAM_RE = re.compile(
    r"(考试|期末|期中|必考|常考|可能考(?!虑)|不考(?!虑)|略过|跳过|打星号|了解即可|一页纸|计算器|"
    r"题型|大题|小题|简答|计算题|证明题|分值|扣分|踩点|往年|真题|开卷|闭卷|平时分|"
    r"易错|容易错|千万别|死记硬背|不要求(?:大家|你们|同学们)?(?:会|掌握|推导|记住|背)|重点|考点|画重点|复习|博资考|重交|补交|"
    r"一定(?:会|要)?考(?!虑)|肯定(?:会)?考(?!虑)|会考(?!虑)|要考(?!虑|察)|不太会去?考|"
    r"考法|怎么考|考过|考到|考你|出题|送分|丢分|得分点|给分(?!成)|拿分|要会做|"
    r"一定要(?:会|掌握|记住|记得)|不用(?:背|记|掌握)|不需要(?:背|记|掌握)|"
    r"易混|容易弄错|常犯|很多人.{0,5}错|(?:可以|直接)秒杀|简便方法|少算|捷径)"
)

FILLER_SUBS = [
    (re.compile(r"(?:嗯+|呃+|啊+)[，,、\s]*"), ""),
    (re.compile(r"(?:那个|这个){2,}"), "这个"),
    (re.compile(r"(?:就是){2,}"), "就是"),
    (re.compile(r"(?:然后){2,}"), "然后"),
    (re.compile(r"([，。？！])\1+"), r"\1"),
]

ACCENT_MAP = {
    "\u0307": "\\dot", "\u02d9": "\\dot", ".": "\\dot",
    "\u0308": "\\ddot", "\u0302": "\\hat", "^": "\\hat",
    "\u0304": "\\bar", "\u0305": "\\bar", "¯": "\\bar",
    "\u0303": "\\tilde", "~": "\\tilde", "\u20d7": "\\vec",
}

PUA_RE = re.compile(r"[\uf000-\uf8ff]")
MOJIBAKE_RE = re.compile(
    r"[\u00a1-\u00af\u00b2-\u00b6\u00b8-\u00d6\u00d8-\u00f6\u00f8-\u00ff"
    r"\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192\u02c6\u02dc"
    r"\u2020-\u2022\u2030\u2039\u203a\u2122]"
)
MATH_VISUAL_RE = re.compile(
    r"([=≤≥≠∈∑∏∫∞∂∇λμσΩΦΨ]|定理|引理|命题|性质|定义|推论|证明|例\s*\d|Example|框图|方框图|电路|矩阵|分布|Algorithm)"
)


def is_text_garbled(txt: str) -> bool:
    """Detect BOTH PUA symbol encoding (PowerPoint/Word) AND legacy GBK-in-Latin1 CJK Type1 LaTeX Beamer mojibake."""
    if PUA_RE.search(txt):
        return True
    compact = re.sub(r"\s+", "", txt)
    if len(compact) < 20:
        return False
    moji = len(MOJIBAKE_RE.findall(compact))
    return moji >= 6 and (moji / len(compact)) >= 0.08


def omml_to_latex(elem: ET.Element | None) -> str:
    if elem is None:
        return ""
    tag = elem.tag
    if tag in (
        f"{M_NS}oMath", f"{M_NS}oMathPara", f"{M_NS}e", f"{M_NS}num",
        f"{M_NS}den", f"{M_NS}sup", f"{M_NS}sub", f"{M_NS}deg", f"{M_NS}lim",
    ):
        return "".join(omml_to_latex(c) for c in elem)
    if tag == f"{M_NS}r":
        return "".join(t.text or "" for t in elem.iter(f"{M_NS}t"))
    if tag == f"{M_NS}f":
        return f"\\frac{{{omml_to_latex(elem.find(f'{M_NS}num'))}}}{{{omml_to_latex(elem.find(f'{M_NS}den'))}}}"
    if tag == f"{M_NS}rad":
        b_s = omml_to_latex(elem.find(f"{M_NS}e"))
        d_s = omml_to_latex(elem.find(f"{M_NS}deg")).strip()
        return f"\\sqrt[{d_s}]{{{b_s}}}" if d_s else f"\\sqrt{{{b_s}}}"
    if tag == f"{M_NS}sSup":
        return f"{{{omml_to_latex(elem.find(f'{M_NS}e'))}}}^{{{omml_to_latex(elem.find(f'{M_NS}sup'))}}}"
    if tag == f"{M_NS}sSub":
        return f"{{{omml_to_latex(elem.find(f'{M_NS}e'))}}}_{{{omml_to_latex(elem.find(f'{M_NS}sub'))}}}"
    if tag == f"{M_NS}sSubSup":
        return (
            f"{{{omml_to_latex(elem.find(f'{M_NS}e'))}}}"
            f"_{{{omml_to_latex(elem.find(f'{M_NS}sub'))}}}"
            f"^{{{omml_to_latex(elem.find(f'{M_NS}sup'))}}}"
        )
    if tag == f"{M_NS}acc":
        chr_el = elem.find(f"{M_NS}accPr/{M_NS}chr")
        ch = chr_el.attrib.get(f"{M_NS}val", "\u0302") if chr_el is not None else "\u0302"
        cmd = ACCENT_MAP.get(ch, "\\hat")
        return f"{cmd}{{{omml_to_latex(elem.find(f'{M_NS}e'))}}}"
    if tag == f"{M_NS}bar":
        return f"\\bar{{{omml_to_latex(elem.find(f'{M_NS}e'))}}}"
    if tag == f"{M_NS}d":
        dpr = elem.find(f"{M_NS}dPr")
        beg = "("
        end = ")"
        if dpr is not None:
            b_el = dpr.find(f"{M_NS}begChr")
            e_el = dpr.find(f"{M_NS}endChr")
            if b_el is not None:
                beg = b_el.attrib.get(f"{M_NS}val", "(")
            if e_el is not None:
                end = e_el.attrib.get(f"{M_NS}val", ")")
        inner = ", ".join(omml_to_latex(e).strip() for e in elem.findall(f"{M_NS}e"))
        return f"{beg}{inner}{end}"
    if tag == f"{M_NS}m":
        rows = [
            " & ".join(omml_to_latex(e).strip() for e in mr.findall(f"{M_NS}e"))
            for mr in elem.findall(f"{M_NS}mr")
        ]
        return "\\begin{matrix} " + " \\\\ ".join(rows) + " \\end{matrix}"
    if tag.endswith("Pr"):
        return ""
    return "".join(omml_to_latex(c) for c in elem)


def docx_p_to_md(p: ET.Element) -> str:
    parts = []
    for child in p:
        if child.tag == f"{W_NS}r":
            parts.append("".join(t.text or "" for t in child.iter(f"{W_NS}t")))
        elif child.tag == f"{M_NS}oMath":
            latex = re.sub(r"\s+", " ", omml_to_latex(child)).strip()
            if latex:
                parts.append(f"${latex}$")
        elif child.tag == f"{M_NS}oMathPara":
            latex = re.sub(r"\s+", " ", omml_to_latex(child)).strip()
            if latex:
                parts.append(f"\n$$\n{latex}\n$$\n")
        elif child.tag in (f"{W_NS}hyperlink", f"{W_NS}ins", f"{W_NS}smartTag"):
            parts.append(docx_p_to_md(child))
    return "".join(parts).strip()


def extract_docx_file(docx: Path, out_dir: Path) -> int:
    out = out_dir / (docx.stem + ".md")
    media_out = out_dir / "docx_media" / re.sub(r"[^\w\u4e00-\u9fff-]+", "_", docx.stem)
    saved_media = []
    with zipfile.ZipFile(docx) as zf:
        root = ET.fromstring(zf.read("word/document.xml"))
        for name in sorted(zf.namelist()):
            if name.startswith("word/media/") and not name.endswith("/"):
                media_out.mkdir(parents=True, exist_ok=True)
                dst = media_out / Path(name).name
                dst.write_bytes(zf.read(name))
                saved_media.append(dst)

    body = root.find(f"{W_NS}body")
    lines = [f"# {docx.name}（无损 OMML → LaTeX 提取）\n"]
    if body is not None:
        for child in body:
            if child.tag == f"{W_NS}p":
                s = docx_p_to_md(child)
                if s:
                    lines.append(s)
            elif child.tag == f"{W_NS}tbl":
                rows_md = []
                for tr in child.findall(f"{W_NS}tr"):
                    cells = []
                    for tc in tr.findall(f"{W_NS}tc"):
                        c_parts = [docx_p_to_md(p) for p in tc.findall(f".//{W_NS}p")]
                        cells.append(" ".join(x for x in c_parts if x).replace("|", "\\|"))
                    if any(cells):
                        rows_md.append("| " + " | ".join(cells) + " |")
                if rows_md:
                    ncols = rows_md[0].count("|") - 1
                    sep = "| " + " | ".join(["---"] * max(1, ncols)) + " |"
                    if len(rows_md) >= 2:
                        lines.append(rows_md[0] + "\n" + sep + "\n" + "\n".join(rows_md[1:]))
                    else:
                        lines.append(rows_md[0])
    if saved_media:
        lines.append("\n---\n### 内嵌原图（可直接用于讲义插图）")
        for mp in saved_media:
            lines.append(f"- `{mp}`")
    out.write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    return len(lines) - 1


def draw_banner_text(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, fill=(255, 255, 255)) -> None:
    """Safely render banner labels with CJK or ASCII fallback (prevents Pillow latin-1 UnicodeEncodeError)."""
    try:
        draw.text(xy, text, fill=fill)
    except UnicodeEncodeError:
        ascii_safe = re.sub(r"[^\x20-\x7e]+", "_", text).strip("_") or "Slide"
        draw.text(xy, ascii_safe, fill=fill)


def make_pdf_tag(pdf: Path) -> str:
    stem = re.sub(r"[^\w\u4e00-\u9fff]+", "_", pdf.stem).strip("_")
    return safe_name(stem[:48] or "pdf_doc")


def extract_pdf_text(pdf: Path, out_dir: Path) -> tuple[Path, int, list[int]]:
    out_txt = out_dir / (pdf.stem + ".txt")
    raw = subprocess.check_output(["pdftotext", "-enc", "UTF-8", str(pdf), "-"], encoding="utf-8", errors="replace")
    pages = raw.split("\f")
    if pages and not pages[-1].strip():
        pages = pages[:-1]
    parts = [f"# {pdf.name}（共 {len(pages)} 页）\n"]
    sparse = []
    for idx, ptxt in enumerate(pages, 1):
        parts.append(f"\n--- [P{idx:02d}] ---\n{ptxt.strip()}\n")
        if len(re.sub(r"\s+", "", ptxt)) < 60:
            sparse.append(idx)
    if sparse:
        parts.append(f"\n> 稀疏/纯图公式页: {sparse}\n")
    out_txt.write_text("\n".join(parts), encoding="utf-8")
    return out_txt, len(pages), sparse


def render_pdf_sheets(pdf: Path, txt_path: Path, sheets_root: Path, max_slide_pages: int = 250) -> dict:
    """Render visual/garbled/formula pages of a slide PDF into 2x2 PNG sheets + individual _pages/."""
    tag = make_pdf_tag(pdf)
    content = txt_path.read_text(encoding="utf-8")
    chunks = re.split(r"\n--- \[P(\d+)\] ---\n", content)
    total_pages = len(chunks) // 2

    info = {
        "pdf": str(pdf),
        "name": pdf.name,
        "tag": tag,
        "total_pages": total_pages,
        "skipped_textbook": False,
        "visual_pages": [],
        "garbled_pages": [],
        "clean_text_pages": [],
        "sheets_count": 0,
        "sheets_dir": str(sheets_root / tag),
    }

    if total_pages == 0:
        return info
    if total_pages > max_slide_pages:
        info["skipped_textbook"] = True
        return info

    visual_pages: list[int] = []
    garbled_pages: list[int] = []
    clean_text_pages: list[int] = []

    for i in range(1, len(chunks), 2):
        pno = int(chunks[i])
        txt = chunks[i + 1].strip()
        compact_len = len(re.sub(r"\s+", "", txt))
        has_pua = is_text_garbled(txt)
        is_sparse = compact_len < 160
        has_math = bool(MATH_VISUAL_RE.search(txt))

        if has_pua:
            garbled_pages.append(pno)
        if pno == 1 or has_pua or (compact_len > 10 and (is_sparse or has_math)):
            visual_pages.append(pno)
        elif compact_len > 10:
            clean_text_pages.append(pno)

    info["visual_pages"] = visual_pages
    info["garbled_pages"] = garbled_pages
    info["clean_text_pages"] = clean_text_pages

    out_dir = sheets_root / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    pages_dir = out_dir / "_pages"
    pages_dir.mkdir(exist_ok=True)
    manifest = out_dir / "manifest.json"

    # Always render all pages of slides once into _pages/ (needed for view-5 PPT auto-alignment & figure cropping)
    from cache import digest, record_render
    previous = load_json(out_dir / "rendered.json", {})
    changed = previous and previous.get("source") != digest(pdf)
    # Only claim files actually emitted by Poppler. Ignore lookalike files left by
    # another deck or a user, including names with a different zero padding.
    def pages(folder):
        return {int(p.stem[5:]): p for p in folder.glob("page-*.png")
                if p.stem[5:].isdigit() and 1 <= int(p.stem[5:]) <= total_pages
                and (folder != pages_dir or not previous or
                     "_pages/" + p.name in previous.get("files", {}))}

    page_files = pages(pages_dir)
    rendered_now = changed or previous.get("released") or len(page_files) < total_pages
    if rendered_now:
        with tempfile.TemporaryDirectory(dir=out_dir) as work:
            subprocess.run(
                ["pdftoppm", "-png", "-r", "150", str(pdf), str(Path(work) / "page")],
                check=True, capture_output=True,
            )
            outputs = pages(Path(work))
            if len(outputs) != total_pages:
                raise RuntimeError(f"课件图片数量异常，请检查 PDF：{pdf}")
            page_files = {n: pages_dir / p.name for n, p in outputs.items()}
            for n, path in outputs.items():
                path.replace(page_files[n])

    # Scanned or pure diagram pages can have no extractable text.
    for i in range(1, total_pages + 1):
        if i in visual_pages or i in clean_text_pages:
            continue
        pf = page_files.get(i)
        if pf:
            with Image.open(pf) as im:
                im.thumbnail((320, 240))
                if ImageStat.Stat(im.convert("L")).stddev[0] > 2:
                    visual_pages.append(i)
    visual_pages.sort()
    if not rendered_now and manifest.exists() and sorted(p for item in load_json(manifest, []) or [] for p in item["pages"]) == visual_pages:
        sheets = load_json(manifest, []) or []
        info["sheets_count"] = len(sheets)
        return info

    # Build 2x2 sheets ONLY for pages that actually need visual inspection (garbled/sparse/math)
    rendered = [(pno, page_files[pno]) for pno in visual_pages if pno in page_files]
    sheets = []
    for idx in range(0, len(rendered), 4):
        batch = rendered[idx : idx + 4]
        imgs = [Image.open(p).convert("RGB") for _, p in batch]
        w = max(im.width for im in imgs)
        h = max(im.height for im in imgs)
        pad, lh = 20, 34
        cols, rows = 2, math.ceil(len(imgs) / 2)
        canvas = Image.new("RGB", (cols * (w + pad) + pad, rows * (h + lh + pad) + pad), (240, 240, 240))
        draw = ImageDraw.Draw(canvas)
        for k, ((pno, _), im) in enumerate(zip(batch, imgs)):
            r, c = divmod(k, 2)
            x, y = pad + c * (w + pad), pad + r * (h + lh + pad)
            draw.rectangle([x, y, x + w, y + lh], fill=(30, 50, 90))
            draw_banner_text(draw, (x + 12, y + 8), f"{tag} [P{pno:02d}]", fill=(255, 255, 255))
            canvas.paste(im, (x, y + lh))
        p_label = f"P{batch[0][0]:02d}-P{batch[-1][0]:02d}"
        sheet_path = out_dir / f"sheet_{idx // 4 + 1:02d}_{p_label}.png"
        canvas.save(sheet_path, optimize=True)
        sheets.append({
            "sheet": (Path("ppt_sheets") / tag / sheet_path.name).as_posix(),
            "pages": [p for p, _ in batch],
            "has_garbled": any(p in garbled_pages for p, _ in batch),
        })
        for im in imgs:
            im.close()

    save_json_atomic(manifest, sheets)
    if rendered_now:
        owned = list(page_files.values())
        owned.extend(out_dir / Path(row["sheet"]).name for row in sheets)
        record_render(out_dir, pdf, owned)
    info["sheets_count"] = len(sheets)
    return info


def to_sec(h: str, m: str, s: str) -> int:
    return int(h) * 3600 + int(m) * 60 + int(s)


def fmt_mmss(sec: int) -> str:
    m, s = divmod(max(0, sec), 60)
    return f"{m:02d}:{s:02d}"


def clean_text(text: str) -> str:
    t = text.strip()
    for pat, repl in FILLER_SUBS:
        t = pat.sub(repl, t)
    return t.strip()


def is_likely_chatter_or_noise(para: str, sec: int) -> bool:
    """Heuristically mark empty/garbled pre-class or post-class ambient noise (kept in file, excluded from gap false alarms)."""
    compact = re.sub(r"[\s，。？！、,.?!]+", "", para)
    if len(compact) < 35:
        return True
    # High ratio of disconnected single-clause filler fragments typical of empty room mic pickup
    sentences = [x for x in re.split(r"[。？！?!]", para) if x.strip()]
    if len(sentences) >= 6:
        avg_len = sum(len(s) for s in sentences) / len(sentences)
        if avg_len < 6.5 and sec > 1500:
            return True
    return False


def process_transcripts(ly: CourseLayout, cfg: dict, custom_exam_re: re.Pattern | None = None) -> dict:
    ly.cleaned_dir.mkdir(parents=True, exist_ok=True)
    ly.signals_dir.mkdir(parents=True, exist_ok=True)

    exam_re = custom_exam_re or TIGHT_EXAM_RE
    course_label = f"{cfg.get('course_code', '')} {cfg.get('course_name', '')}".strip() or ly.root.name
    cal_map = cfg.get("calendar_map", {})

    files = sorted(ly.raw_transcripts.glob("*.txt"))
    by_date: dict[str, list[Path]] = {}
    for fp in files:
        m_date = re.search(r"(\d{4}-\d{2}-\d{2})", fp.name)
        if m_date:
            by_date.setdefault(m_date.group(1), []).append(fp)

    weeks_index: dict[str, list[dict]] = {}
    all_sig_lines = [
        f"# {course_label} 全学期高纯度考务/重点/易错底账（Tight Signal Ledger）",
        "",
        "> 仅列候选，逐条对照完整字幕核验。不得由关键词推断考不考。",
        "",
    ]

    total_paras = 0
    total_sig_paras = 0
    total_chars = 0
    total_sig_chars = 0

    for w_idx, dt_str in enumerate(sorted(by_date), 1):
        c_info = cal_map.get(dt_str, {})
        acad_w = c_info.get("academic_week")
        w_idx = c_info.get("lecture_seq", w_idx)
        w_tag = f"W{w_idx:02d}" + (f" / 校历第{acad_w}周" if acad_w else "")

        week_sig_lines = [f"# {course_label} · {w_tag} ({dt_str}) 高纯度考务与强警示底账\n"]
        week_vids = []

        for fp in sorted(by_date[dt_str]):
            lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
            hdr = lines[0] if lines else fp.name
            vid_m = re.search(r"录像\s*ID[：:]\s*(\d+)", "\n".join(lines[:5]))
            if not vid_m:
                vid_m = re.search(r"-(\d+)\.txt$", fp.name)
            vid = int(vid_m.group(1)) if vid_m else 0
            per_m = re.search(r"第\s*(\d+)\s*节", hdr)
            period = int(per_m.group(1)) if per_m else 0

            # Merge raw ASR lines into ~260-char / <=65s natural paragraphs
            merged_paras: list[tuple[int, int, str]] = []
            buf: list[str] = []
            buf_start: int | None = None
            buf_end = 0
            for line in lines:
                m = SEG_RE.match(line.strip())
                if not m:
                    continue
                start = to_sec(m.group(1), m.group(2), m.group(3))
                end = to_sec(m.group(4), m.group(5), m.group(6))
                c = clean_text(m.group(7))
                if not c:
                    continue
                if buf_start is None:
                    buf_start = start
                buf.append(c)
                buf_end = end
                if sum(len(x) for x in buf) >= 260 or (end - buf_start) >= 65:
                    merged_paras.append((buf_start, buf_end, "".join(buf)))
                    buf, buf_start = [], None
            if buf and buf_start is not None:
                merged_paras.append((buf_start, buf_end, "".join(buf)))

            out_blocks = [
                f"# {course_label} · {w_tag} {dt_str} 第 {period} 节（录像 ID: {vid}）清洗字幕（共 {len(merged_paras)} 段）\n"
            ]
            p_sigs: list[str] = []
            substantive_ids: list[int] = []
            para_meta: list[dict] = []

            candidates = []
            spans = []
            whole = "".join(t for _, _, t in merged_paras)
            offset = 0
            for p_idx, (st, en, para) in enumerate(merged_paras, 1):
                total_paras += 1
                total_chars += len(para)
                matches = list(exam_re.finditer(para))
                noisy = not matches and is_likely_chatter_or_noise(para, st)
                if not noisy:
                    substantive_ids.append(p_idx)
                para_meta.append({"id": p_idx, "start": st, "end": en, "chars": len(para), "noise": noisy})
                tag_id = f"§{p_idx:02d}"
                out_blocks.append(f"[{tag_id} {fmt_mmss(st)}] {para}")
                for match in matches:
                    lo, hi = max(0, offset + match.start() - 60), offset + match.end() + 60
                    cid = f"C{len(candidates)+1:02d}"
                    candidates.append(dict(id=cid, para=p_idx, word=match[0], time=fmt_mmss(st),
                                           snippet=whole[lo:hi]))
                    if spans and spans[-1][1] >= lo:
                        spans[-1][1] = hi
                        spans[-1][2].append(cid)
                    else:
                        spans.append([lo, hi, [cid]])
                if matches:
                    total_sig_paras += 1
                offset += len(para)
            for lo, hi, refs in spans:
                snippet = whole[lo:hi]
                c = candidates[int(refs[0][1:])-1]
                p_sigs.append(f"- [§{c['para']:02d} {c['time']}] {','.join(refs)} {snippet}")
                total_sig_chars += len(snippet)
            if candidates:
                out_blocks.append("候选（按段内出现顺序，逐条核对）\n" + " ".join(
                    f"{c['id']}=§{c['para']:02d}/{c['word']}" for c in candidates))
            if p_sigs:
                week_sig_lines.append(f"\n## 第 {period} 节（录像 ID: {vid}）\n")
                week_sig_lines.extend(p_sigs)
                all_sig_lines.append(f"### {w_tag} {dt_str} 第 {period} 节（`{vid}`）")
                all_sig_lines.extend(p_sigs)
                all_sig_lines.append("")

            clean_path = ly.cleaned_dir / f"{dt_str}_p{period:02d}_{vid}.md"
            clean_full = "\n\n".join(out_blocks) + "\n"
            digest = fingerprint(clean_full.encode())
            clean_path.write_bytes(clean_full.encode("utf-8"))

            week_vids.append({
                "week": w_idx,
                "academic_week": acad_w,
                "date": dt_str,
                "period": period,
                "videoId": vid,
                "cleanedPath": str(clean_path),
                "chars": len(clean_full),
                "paraCount": len(merged_paras),
                "substantiveParas": substantive_ids,
                "paraMeta": para_meta,
                "rawName": fp.name, "rawDigest": fingerprint(fp.read_bytes().replace(b"\r\n", b"\n")),
                "digest": digest, "candidates": candidates,
            })

        week_vids.sort(key=lambda x: x["period"])
        weeks_index[dt_str] = week_vids
        (ly.signals_dir / f"{dt_str}_exam_signals.md").write_text("\n".join(week_sig_lines) + "\n", encoding="utf-8")

    (ly.signals_dir / "exam_signals_all.md").write_text("\n".join(all_sig_lines) + "\n", encoding="utf-8")
    # Leave versioned legacy indexes intact. New readers prefer the canonical file.
    ly.save_index(ly.cache / "weeks_index.json", weeks_index)

    hit_pct = (total_sig_chars / max(1, total_chars)) * 100
    print(
        f"Transcripts: {len(weeks_index)} weeks, {sum(len(v) for v in weeks_index.values())} periods, "
        f"{total_paras} §-paras ({total_chars:,} chars)"
    )
    print(
        f"Exam candidates: {total_sig_paras}/{total_paras} paras ({hit_pct:.1f}% text, {total_sig_chars:,} chars) -> "
        f"{ly.signals_dir / 'exam_signals_all.md'}"
    )
    return weeks_index


def main() -> None:
    ap = argparse.ArgumentParser(description="Step 1: Zero-token lossless local preprocessing.")
    ap.add_argument("--course-dir", required=True, help="Target course directory")
    ap.add_argument("--max-slide-pages", type=int, default=250, help="Skip 2x2 sheet tiling for textbooks above this page count")
    ap.add_argument("--no-sheets", action="store_true", help="Skip PDF 2x2 PNG sheet rendering")
    ap.add_argument("--workers", type=int, default=4, help="Parallel PDF rendering workers")
    args = ap.parse_args()

    ly = CourseLayout(args.course_dir)
    ly.ensure_dirs()
    cfg = load_json(ly.config_path, {}) or {}

    # 1. Extract all DOCX (from canvas_files + extra_materials)
    docx_files = sorted(ly.canvas_files.glob("*.docx")) + sorted(ly.extra_dir.glob("*.docx"))
    for df in docx_files:
        n_blk = extract_docx_file(df, ly.canvas_text)
        print(f"DOCX(OMML) -> {df.stem}.md ({n_blk} blocks)")

    # 2. Extract PDF text (from canvas_files + extra_materials)
    pdf_files = sorted(ly.canvas_files.glob("*.pdf")) + sorted(ly.extra_dir.glob("*.pdf"))
    tags = {}
    for pdf in pdf_files:
        tag = make_pdf_tag(pdf).casefold()
        if tag in tags:
            sys.exit(f"课件标签重名，请先重命名其中一份，避免覆盖：{tags[tag]} 和 {pdf}")
        tags[tag] = pdf
    pdf_txt_pairs: list[tuple[Path, Path]] = []
    if not shutil.which("pdftotext"):
        print("[WARN] pdftotext missing; skipping PDF extraction.", file=sys.stderr)
    else:
        for pf in pdf_files:
            txt_p, n_pages, sparse = extract_pdf_text(pf, ly.canvas_text)
            pdf_txt_pairs.append((pf, txt_p))
            print(f"PDF text -> {txt_p.name} ({n_pages} pages, {len(sparse)} sparse)")

    # 3. Render 2x2 PNG sheets & individual _pages/ for slide PDFs
    pdf_index = []
    if not args.no_sheets and pdf_txt_pairs:
        if not shutil.which("pdftoppm") or Image is None:
            print("[WARN] pdftoppm or Pillow missing; skipping PPT PNG sheets.", file=sys.stderr)
        else:
            with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
                futs = [
                    ex.submit(render_pdf_sheets, pf, tp, ly.ppt_sheets_dir, args.max_slide_pages)
                    for pf, tp in pdf_txt_pairs
                ]
                for f in futs:
                    info = f.result()
                    pdf_index.append(info)
                    if info["skipped_textbook"]:
                        print(f"PDF sheets ({info['tag']}): SKIPPED textbook ({info['total_pages']} pages > {args.max_slide_pages})")
                    else:
                        print(
                            f"PDF sheets ({info['tag']}): {info['total_pages']}p "
                            f"(visual={len(info['visual_pages'])}, garbled={len(info['garbled_pages'])}) -> {info['sheets_count']} sheets"
                        )
            ly.save_index(ly.ppt_sheets_dir / "pdf_index.json", pdf_index)

    # 4. Transcript cleaning + § numbering + Tight exam ledger
    custom_words = cfg.get("extra_exam_keywords") or []
    custom_re = None
    if custom_words:
        joined = "|".join(re.escape(w) for w in custom_words)
        custom_re = re.compile(TIGHT_EXAM_RE.pattern[:-1] + "|" + joined + ")")
    process_transcripts(ly, cfg, custom_re)

    # Refresh dashboard
    render_dashboard(ly.root)
    print("Step 1 preprocessing complete!")
    print(f'预算预估：sjtu-review estimate --course-dir "{ly.root}" --task full')


if __name__ == "__main__":
    main()
