#!/usr/bin/env python3
"""Step 6 & Step 7: Generalized Two-Tone Scholarly Print Markdown -> XeLaTeX -> PDF compiler.
Preserves the user-approved restrained two-tone scholarly print aesthetic:
  - Pure white paper + charcoal ink (#1A1A1A)
  - Muted academic navy (#1E4B7A / #35618A) headings & hairline rules
  - Whisper-pale tint (#F7F9FC) ONLY on table headers, roadmaps, and callout boxes
  - Muted rust (#9E3B2A) ONLY for critical warnings & exam priority markers
  - Borderless figures, classic three-line booktabs tables, zero heavy AI color blocks

Upgrades over v1:
  - Dynamic course header (auto-detected from H1 or --course-header)
  - Built-in 0-Token static pre-audit (images, file:// links, balanced $$, math-pipe protection)
  - Supports fenced code blocks & multi-language example headers (例 / 例题 / Example)
  - Maps Overfull \\hbox warnings back to exact LaTeX/source context
  - Optional --preview-dir renders 3x2 contact sheets for Tier-1 lightweight visual QA
  - Optional --cheatsheet compiles compact 2- or 3-column A4 Exam Cheat Sheet ("一页纸")
"""
from __future__ import annotations

import argparse
import glob
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from _platform import local_file, windows_fonts


def detect_font_blocks() -> tuple[str, str]:
    """Detect installed CJK and Latin fonts across Windows, Linux & macOS with graceful fallback."""
    zh_found = windows_fonts()
    all_found: set[str] = set()
    fc = shutil.which("fc-list")
    if fc:
        try:
            for line in subprocess.check_output([fc, ":lang=zh", "family"], encoding="utf-8", errors="replace", timeout=10).splitlines():
                for f in line.split(","):
                    if f.strip():
                        zh_found.add(f.strip())
            for line in subprocess.check_output([fc, ":", "family"], encoding="utf-8", errors="replace", timeout=10).splitlines():
                for f in line.split(","):
                    if f.strip():
                        all_found.add(f.strip())
        except Exception:
            pass

    if os.name == "nt" and {"SimSun", "Microsoft YaHei"} <= windows_fonts():
        # Server images often lack KaiTi/FangSong required by ctex's Windows
        # preset. Load the installed TTCs directly, including on English hosts.
        fonts = Path(os.environ["WINDIR"]) / "Fonts"
        bold = "msyhbd.ttc" if (fonts / "msyhbd.ttc").is_file() else "msyh.ttc"
        options = f"Path={{{fonts.as_posix()}/}},BoldFont={{{bold}}}"
        cjk_block = (
            f"\\setCJKmainfont[{options}]{{simsun.ttc}}\n"
            f"\\setCJKsansfont[{options}]{{msyh.ttc}}\n"
            f"\\setCJKmonofont[{options}]{{msyh.ttc}}\n"
        )
    elif "Noto Serif CJK SC" in zh_found and "Noto Sans CJK SC" in zh_found:
        italic = "AR PL KaitiM GB" if "AR PL KaitiM GB" in zh_found else "Noto Serif CJK SC"
        mono = "Noto Sans Mono CJK SC" if "Noto Sans Mono CJK SC" in zh_found else "Noto Sans CJK SC"
        cjk_block = (
            f"\\setCJKmainfont[BoldFont={{Noto Sans CJK SC Bold}},ItalicFont={{{italic}}}]{{Noto Serif CJK SC}}\n"
            f"\\setCJKsansfont[BoldFont={{Noto Sans CJK SC Bold}}]{{Noto Sans CJK SC}}\n"
            f"\\setCJKmonofont{{{mono}}}\n"
        )
    elif "Source Han Serif SC" in zh_found:
        sans = "Source Han Sans SC" if "Source Han Sans SC" in zh_found else "Source Han Serif SC"
        cjk_block = f"\\setCJKmainfont{{Source Han Serif SC}}\n\\setCJKsansfont{{{sans}}}\n\\setCJKmonofont{{{sans}}}\n"
    elif "Songti SC" in zh_found:
        sans = "PingFang SC" if "PingFang SC" in zh_found else "Heiti SC"
        cjk_block = f"\\setCJKmainfont{{Songti SC}}\n\\setCJKsansfont{{{sans}}}\n\\setCJKmonofont{{{sans}}}\n"
    elif "FandolSong" in zh_found and os.name != "nt":
        cjk_block = "\\setCJKmainfont{FandolSong}\n\\setCJKsansfont{FandolHei}\n\\setCJKmonofont{FandolFang}\n"
    else:
        cjk_block = "% Using ctex default CJK font configuration\n"

    # Cross-platform Latin font detection (Linux DejaVu / TeX Gyre, macOS Times/Helvetica/Menlo, or Latin Modern default)
    if "DejaVu Serif" in all_found and "DejaVu Sans" in all_found:
        mono_lat = "DejaVu Sans Mono" if "DejaVu Sans Mono" in all_found else "DejaVu Sans"
        latin_block = f"\\setmainfont{{DejaVu Serif}}\n\\setsansfont{{DejaVu Sans}}\n\\setmonofont{{{mono_lat}}}\n"
    elif "Times New Roman" in all_found and "Helvetica Neue" in all_found:
        mono_lat = "Menlo" if "Menlo" in all_found else "Courier New"
        latin_block = f"\\setmainfont{{Times New Roman}}\n\\setsansfont{{Helvetica Neue}}\n\\setmonofont{{{mono_lat}}}\n"
    elif "TeX Gyre Termes" in all_found:
        sans_lat = "TeX Gyre Heros" if "TeX Gyre Heros" in all_found else "TeX Gyre Termes"
        mono_lat = "TeX Gyre Cursor" if "TeX Gyre Cursor" in all_found else sans_lat
        latin_block = f"\\setmainfont{{TeX Gyre Termes}}\n\\setsansfont{{{sans_lat}}}\n\\setmonofont{{{mono_lat}}}\n"
    else:
        latin_block = "% Using default Latin Modern fonts\n"

    return cjk_block, latin_block


def build_preamble(course_header: str, cheatsheet: bool = False, cols: int = 2) -> str:
    cjk_block, latin_block = detect_font_blocks()
    # On non-Chinese Windows installations ctex's OS default expects missing system fonts.
    fontset = ""
    if os.name == "nt":
        fontset = ",fontset=none" if {"SimSun", "Microsoft YaHei"} <= windows_fonts() else ",fontset=fandol"
    if cheatsheet:
        geom = r"\usepackage[a4paper,landscape,top=0.9cm,bottom=0.9cm,left=1.0cm,right=1.0cm,headheight=14pt]{geometry}"
        docclass = r"\documentclass[8pt,a4paper]{article}"
        spacing = r"""
\linespread{1.12}\selectfont
\setlength{\parindent}{0pt}
\setlength{\parskip}{2pt}
\setlength{\abovedisplayskip}{2.5pt}
\setlength{\belowdisplayskip}{2.5pt}
\setlength{\columnsep}{12pt}
\setlength{\columnseprule}{0.35pt}
\def\columnseprulecolor{\color{ruleLight}}
"""
        sec_fmt = r"""
\titleformat{\section}{\sffamily\normalsize\bfseries\color{acadNavy}}{}{0pt}{}[\vspace{-2pt}{\color{acadNavy!50}\titlerule[0.6pt]}]
\titlespacing*{\section}{0pt}{6pt}{3pt}
\titleformat{\subsection}{\sffamily\small\bfseries\color{acadSlate}}{}{0pt}{}
\titlespacing*{\subsection}{0pt}{4pt}{1.5pt}
\titleformat{\subsubsection}{\sffamily\footnotesize\bfseries\color{inkDark}}{}{0pt}{}
\titlespacing*{\subsubsection}{0pt}{3pt}{1pt}
"""
        extra_pkg = r"\usepackage{multicol}"
    else:
        geom = r"\usepackage[a4paper,top=2.2cm,bottom=2.2cm,left=2.2cm,right=2.2cm,headheight=20pt]{geometry}"
        docclass = r"\documentclass[10.5pt,a4paper]{article}"
        spacing = r"""
\linespread{1.30}\selectfont
\setlength{\parindent}{0pt}
\setlength{\parskip}{4.5pt}
\setlength{\abovedisplayskip}{6.5pt}
\setlength{\belowdisplayskip}{6.5pt}
\setlength{\abovedisplayshortskip}{4pt}
\setlength{\belowdisplayshortskip}{4pt}
"""
        sec_fmt = r"""
\titleformat{\section}
  {\Needspace{12\baselineskip}\sffamily\Large\bfseries\color{acadNavy}}
  {}{0pt}{}
  [\vspace{-3pt}{\color{acadNavy!45}\titlerule[0.75pt]}]
\titlespacing*{\section}{0pt}{18pt}{8pt}

\titleformat{\subsection}
  {\Needspace{10\baselineskip}\sffamily\large\bfseries\color{acadSlate}}
  {}{0pt}{}
\titlespacing*{\subsection}{0pt}{13pt}{4.5pt}

\titleformat{\subsubsection}
  {\Needspace{9\baselineskip}\sffamily\normalsize\bfseries\color{inkDark}}
  {}{0pt}{}
\titlespacing*{\subsubsection}{0pt}{9pt}{3pt}
"""
        extra_pkg = ""

    return rf"""{docclass}

\usepackage[UTF8,heading=true,scheme=plain{fontset}]{{ctex}}
{geom}
\usepackage{{amsmath,amssymb,mathtools,bm}}
\usepackage{{graphicx}}
\usepackage{{xcolor}}
\usepackage{{colortbl}}
\usepackage{{booktabs}}
\usepackage{{tabularx}}
\usepackage{{array}}
\usepackage{{enumitem}}
\usepackage{{fancyhdr}}
\usepackage{{lastpage}}
\usepackage{{needspace}}
\usepackage{{titlesec}}
\usepackage{{fvextra}}
\usepackage[most]{{tcolorbox}}
\usepackage{{tikz}}
{extra_pkg}
\usetikzlibrary{{arrows.meta,positioning}}
\usepackage[colorlinks=true,linkcolor=black,urlcolor=black,citecolor=black,bookmarks=true,bookmarksnumbered=false,pdfstartview=FitH]{{hyperref}}

{cjk_block}
{latin_block}

\definecolor{{inkBlack}}{{HTML}}{{1A1A1A}}
\definecolor{{inkDark}}{{HTML}}{{2F3640}}
\definecolor{{inkMuted}}{{HTML}}{{606A78}}
\definecolor{{acadNavy}}{{HTML}}{{1E4B7A}}
\definecolor{{acadSlate}}{{HTML}}{{35618A}}
\definecolor{{acadRust}}{{HTML}}{{9E3B2A}}
\definecolor{{ruleDark}}{{HTML}}{{2D4F73}}
\definecolor{{ruleLight}}{{HTML}}{{CFD8E3}}
\definecolor{{whisperBlue}}{{HTML}}{{F7F9FC}}
\definecolor{{whisperWarm}}{{HTML}}{{FCF8F6}}
\definecolor{{whisperGray}}{{HTML}}{{F8F9FA}}

\color{{inkBlack}}
{spacing}
\widowpenalty=10000
\clubpenalty=10000
\displaywidowpenalty=10000

\setlist[itemize]{{leftmargin=1.4em,itemsep=1.5pt,topsep=2.5pt,parsep=0.8pt,label={{\color{{acadSlate}}\textbullet}}}}
\setlist[enumerate]{{leftmargin=1.6em,itemsep=2pt,topsep=2.5pt,parsep=0.8pt}}

\pagestyle{{fancy}}
\fancyhf{{}}
\fancyhead[L]{{\sffamily\footnotesize\color{{inkMuted}}{escape_latex_prose(course_header)}}}
\fancyhead[R]{{\sffamily\footnotesize\color{{inkMuted}}\docshorttitle}}
\fancyfoot[C]{{\footnotesize\color{{inkMuted}}—\ \thepage\ / \pageref{{LastPage}}\ —}}
\renewcommand{{\headrulewidth}}{{0.4pt}}
\renewcommand{{\headrule}}{{\hbox to\headwidth{{\color{{ruleLight}}\leaders\hrule height \headrulewidth\hfill}}}}
\renewcommand{{\footrulewidth}}{{0pt}}

{sec_fmt}

\newcommand{{\exheader}}[1]{{%
  \par\Needspace{{8\baselineskip}}%
  \vspace{{7pt}}%
  {{\color{{ruleLight}}\hrule height 0.6pt}}%
  \vspace{{3pt}}%
  {{\sffamily\normalsize\bfseries\color{{acadNavy}}#1}}%
  \par\vspace{{2pt}}%
  \addcontentsline{{toc}}{{subsubsection}}{{#1}}%
}}

\newtcolorbox{{tipbox}}{{
  enhanced, breakable, colback=whisperBlue, colframe=acadSlate,
  boxrule=0pt, leftrule=1.6pt, arc=0pt, top=4.5pt, bottom=4.5pt, left=9pt, right=7pt,
  before skip=5pt, after skip=5pt
}}
\newtcolorbox{{warnbox}}{{
  enhanced, breakable, colback=whisperWarm, colframe=acadRust,
  boxrule=0pt, leftrule=1.8pt, arc=0pt, top=4.5pt, bottom=4.5pt, left=9pt, right=7pt,
  before skip=5pt, after skip=5pt
}}
\newtcolorbox{{impbox}}{{
  enhanced, breakable, colback=whisperBlue, colframe=acadNavy,
  boxrule=0pt, leftrule=1.8pt, arc=0pt, top=4.5pt, bottom=4.5pt, left=9pt, right=7pt,
  before skip=5pt, after skip=5pt
}}
\newtcolorbox{{notebox}}{{
  enhanced, breakable, colback=whisperGray, colframe=ruleLight,
  boxrule=0pt, leftrule=1.4pt, arc=0pt, top=4pt, bottom=4pt, left=9pt, right=7pt,
  before skip=4.5pt, after skip=4.5pt
}}
\newtcolorbox{{codebox}}{{
  enhanced, breakable, colback=whisperGray, colframe=ruleLight,
  boxrule=0.4pt, arc=1.5pt, top=4pt, bottom=4pt, left=8pt, right=8pt,
  before skip=5pt, after skip=5pt
}}

\newcommand{{\bRed}}{{{{\sffamily\bfseries\color{{acadRust}}■}}\hspace{{3pt}}}}
\newcommand{{\bAmber}}{{{{\sffamily\bfseries\color{{acadSlate}}◆}}\hspace{{3pt}}}}
\newcommand{{\bGreen}}{{{{\sffamily\bfseries\color{{inkMuted}}○}}\hspace{{3pt}}}}
\newcommand{{\bWarn}}{{{{\sffamily\bfseries\color{{acadRust}}[注意]}}\hspace{{2pt}}}}
\newcommand{{\bFire}}{{{{\sffamily\bfseries\color{{acadRust}}★}}\hspace{{2pt}}}}
\newcommand{{\cnum}}[1]{{\tikz[baseline=(char.base)]\node[shape=circle,draw=acadSlate!80,line width=0.45pt,fill=white,inner sep=0.7pt,font=\sffamily\scriptsize\color{{acadNavy}}] (char) {{#1}};\hspace{{1pt}}}}
\newcommand{{\code}}[1]{{{{\ttfamily\small #1}}}}

\newcommand{{\docfig}}[3]{{%
  \par\Needspace{{10\baselineskip}}%
  \begin{{center}}
  \vspace{{2pt}}
  \includegraphics[width=#2\textwidth]{{#1}}\\[4pt]
  {{\sffamily\footnotesize\color{{inkMuted}}#3}}
  \vspace{{2pt}}
  \end{{center}}\par
}}

\renewcommand{{\arraystretch}}{{1.30}}
\newcolumntype{{Y}}{{>{{\raggedright\arraybackslash}}X}}
\newcolumntype{{L}}[1]{{>{{\raggedright\arraybackslash}}p{{#1}}}}
"""


def escape_latex_prose(s: str) -> str:
    s = s.replace("\\", r"\textbackslash{}")
    for ch, rep in [
        ("&", r"\&"), ("%", r"\%"), ("$", r"\$"), ("#", r"\#"),
        ("_", r"\_"), ("{", r"\{"), ("}", r"\}"),
        ("~", r"\textasciitilde{}"), ("^", r"\textasciicircum{}"),
    ]:
        s = s.replace(ch, rep)
    for old, new in [
        ("①", r"\cnum{1}"), ("②", r"\cnum{2}"), ("③", r"\cnum{3}"),
        ("④", r"\cnum{4}"), ("⑤", r"\cnum{5}"), ("⑥", r"\cnum{6}"),
        ("⑦", r"\cnum{7}"), ("⑧", r"\cnum{8}"), ("⑨", r"\cnum{9}"),
        ("🔴", r"\bRed "), ("🟡", r"\bAmber "), ("🟢", r"\bGreen "),
        ("⚠️", r"\bWarn "), ("⚠", r"\bWarn "), ("🔥", r"\bFire "),
        ("→", r"$\rightarrow$"), ("↔", r"$\leftrightarrow$"),
        ("≠", r"$\neq$"), ("≤", r"$\le$"), ("≥", r"$\ge$"),
        ("×", r"$\times$"), ("·", r"$\cdot$"), ("±", r"$\pm$"),
    ]:
        s = s.replace(old, new)
    return s


def escape_with_tokens(s: str, tokens: list[str]) -> str:
    parts = re.split(r"(\x00T\d+\x00)", s)
    out = []
    for p in parts:
        m = re.match(r"^\x00T(\d+)\x00$", p)
        out.append(tokens[int(m.group(1))] if m else escape_latex_prose(p))
    return "".join(out)


def convert_inline(text: str) -> str:
    tokens: list[str] = []

    def stash(latex_str: str) -> str:
        idx = len(tokens)
        tokens.append(latex_str)
        return f"\x00T{idx}\x00"

    text = re.sub(r"(?<!\\)\$(.+?)(?<!\\)\$", lambda m: stash(f"${m.group(1)}$"), text)
    text = re.sub(r"`([^`]+)`", lambda m: stash(r"\code{" + escape_latex_prose(m.group(1)) + "}"), text)

    def link_repl(m):
        label = escape_with_tokens(m.group(1), tokens)
        url = m.group(2)
        if url.startswith("file://"):
            return stash(r"\textcolor{acadSlate}{" + label + "}")
        safe_url = url.replace("%", r"\%").replace("#", r"\#")
        return stash(r"\href{" + safe_url + "}{" + label + "}")

    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link_repl, text)
    text = re.sub(r"<br\s*/?>", lambda _: stash(r"\newline "), text)
    text = re.sub(r"\*\*(.+?)\*\*", lambda m: stash(r"\textbf{" + escape_with_tokens(m.group(1), tokens) + "}"), text)
    text = re.sub(r"(?<!\*)\*([^*]+?)\*(?!\*)", lambda m: stash(r"\textit{" + escape_with_tokens(m.group(1), tokens) + "}"), text)
    return escape_with_tokens(text, tokens)


def split_md_table_row(line: str) -> list[str]:
    """Split a Markdown pipe table row while safely ignoring `|` inside `$...$` math spans or `\\|`."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells = []
    buf = []
    in_math = False
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            buf.append(r"\lvert " if in_math else "|")
            i += 2
            continue
        if ch == "$" and (i == 0 or s[i - 1] != "\\"):
            in_math = not in_math
            buf.append(ch)
            i += 1
            continue
        if ch == "|" and not in_math:
            cells.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


def render_mermaid_flowchart(block_lines: list[str]) -> str:
    raw = "\n".join(block_lines)
    nodes = {}
    order = []
    for m in re.finditer(r'([A-Za-z0-9_]+)\["([^"]+)"\]', raw):
        nid, label = m.group(1), m.group(2)
        if nid not in nodes:
            nodes[nid] = label
            order.append(nid)
    if not order:
        return ""
    n = min(len(order), 5)
    order = order[:n]
    box_w = f"{(14.4 - 1.1 * (n - 1)) / n:.2f}cm"
    tikz = [
        r"\begin{center}", r"\vspace{2pt}", r"\begin{tikzpicture}[",
        r"  node distance=0.80cm,",
        f"  stage/.style={{rectangle, rounded corners=2pt, draw=acadSlate!75, fill=whisperBlue, line width=0.65pt, text width={box_w}, minimum height=1.25cm, align=center, font=\\sffamily\\small, inner sep=5pt}},",
        r"  arr/.style={-{Stealth[length=5.5pt,width=4.5pt]}, line width=0.8pt, color=acadNavy}",
        r"]",
    ]
    for i, nid in enumerate(order):
        parts = re.split(r"<br\s*/?>|\\n", nodes[nid])
        if len(parts) >= 2:
            lbl = r"\textbf{\color{acadNavy}" + convert_inline(parts[0]) + r"}\\[2pt]{\footnotesize\color{inkMuted}" + convert_inline(" ".join(parts[1:])) + "}"
        else:
            lbl = r"\textbf{" + convert_inline(parts[0]) + r"}"
        if i == 0:
            tikz.append(f"  \\node[stage] ({nid}) {{{lbl}}};")
        else:
            prev = order[i - 1]
            tikz.append(f"  \\node[stage, right=of {prev}] ({nid}) {{{lbl}}};")
            tikz.append(f"  \\draw[arr] ({prev}) -- ({nid});")
    tikz.extend([r"\end{tikzpicture}", r"\vspace{2pt}", r"\end{center}"])
    return "\n".join(tikz)


def render_table(table_lines: list[str], cheatsheet: bool = False) -> str:
    rows = [split_md_table_row(line) for line in table_lines]
    if len(rows) < 2:
        return ""
    header = rows[0]
    body = rows[2:]
    ncols = len(header)
    max_lens = [0] * ncols
    for r in [header] + body:
        for i in range(min(ncols, len(r))):
            plain = re.sub(r"\$[^$]*\$|\*\*|\*|`|\[|\]\([^)]*\)|<br\s*/?>", "", r[i])
            max_lens[i] = max(max_lens[i], len(plain))

    if ncols == 2:
        colspec = "L{2.2cm} Y" if cheatsheet else "L{2.8cm} Y"
    elif ncols == 3:
        colspec = "L{1.8cm} Y Y" if cheatsheet else "L{2.3cm} Y Y"
    elif ncols == 5:
        colspec = "L{1.85cm} L{1.55cm} L{2.15cm} L{3.0cm} Y" if max_lens[1] <= 12 else "L{1.8cm} L{2.55cm} L{2.55cm} L{2.25cm} Y"
    else:
        colspec = " ".join(["L{2.3cm}"] + ["Y"] * (ncols - 1))

    size_cmd = r"\scriptsize" if cheatsheet else r"\small"
    width_expr = r"\linewidth" if cheatsheet else r"\textwidth"
    out = [
        r"\par\Needspace{7\baselineskip}" if not cheatsheet else "",
        r"\begin{center}",
        size_cmd,
        f"\\begin{{tabularx}}{{{width_expr}}}{{{colspec}}}",
        r"\toprule[0.9pt]",
        r"\rowcolor{whisperBlue}",
        " & ".join(r"\sffamily\bfseries\color{acadNavy} " + convert_inline(c) for c in header) + r" \\",
        r"\midrule[0.5pt]",
    ]
    for r_idx, r in enumerate(body):
        padded = r + [""] * (ncols - len(r))
        out.append(" & ".join(convert_inline(c) for c in padded[:ncols]) + r" \\")
        if r_idx < len(body) - 1:
            if ncols == 5 and body[r_idx + 1][0].strip() != "":
                out.append(r"\addlinespace[2pt]\midrule[0.3pt]\addlinespace[2pt]")
            else:
                out.append(r"\addlinespace[3pt]" if not cheatsheet else r"\addlinespace[1.5pt]")
    out.extend([r"\bottomrule[0.9pt]", r"\end{tabularx}", r"\end{center}\par"])
    return "\n".join(x for x in out if x)


def static_audit(md_text: str, base_dir: str) -> dict:
    """0-Token static pre-audit before XeLaTeX compilation."""
    issues = []
    imgs = re.findall(r'<img\s+[^>]*src="([^"]+)"', md_text) + re.findall(r"!\[[^\]]*\]\(([^)]+)\)", md_text)
    missing_imgs = [im for im in imgs if not im.startswith("http") and not (local_file(im) if im.startswith("file://") else Path(base_dir) / im).exists()]
    if missing_imgs:
        issues.append(f"Missing image(s): {missing_imgs}")

    links = re.findall(r"\((file://[^)#]+)", md_text)
    missing_links = [l for l in links if not local_file(l).exists()]
    if missing_links:
        issues.append(f"Broken file:// link(s): {missing_links}")

    dd_count = len(re.findall(r"(?<!\\)\$\$", md_text))
    if dd_count % 2 != 0:
        issues.append(f"Unbalanced $$ display math markers (count={dd_count})")

    pipe_warn = []
    for ln, line in enumerate(md_text.splitlines(), 1):
        if line.strip().startswith("|") and re.search(r"\$[^$]*\|[^$]*\$", line):
            pipe_warn.append(ln)
    return {
        "ok": len(issues) == 0,
        "images": len(imgs),
        "file_links": len(links),
        "display_math_delims": dd_count,
        "table_math_pipe_lines": pipe_warn,
        "issues": issues,
    }


def parse_markdown_to_latex(md_text: str, base_dir: str, course_header: str | None = None, cheatsheet: bool = False,
                            assets: dict[Path, str] | None = None) -> tuple[str, str, str, str]:
    def image_name(src: str) -> str:
        path = (local_file(src) if src.startswith("file://") else Path(base_dir) / src).resolve()
        if assets is None:
            return path.as_posix()
        ext = path.suffix.lower()
        if ext not in {".jpg", ".jpeg", ".png", ".pdf", ".bmp", ".eps"}:
            raise ValueError(f"Unsupported image format: {path.name}")
        return assets.setdefault(path, f"fig_{len(assets) + 1:04d}{ext}")

    lines = md_text.splitlines()
    title = "课程终极复习讲义"
    short_title = "复习讲义"
    detected_course = course_header or "课程复习讲义"
    subtitle_lines = []

    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines) and lines[i].startswith("# "):
        title = lines[i][2:].strip()
        m_c = re.match(r"^([A-Za-z0-9\-]*《[^》]+》)\s*(.*)$", title)
        if m_c:
            if not course_header:
                detected_course = m_c.group(1) + " 复习讲义"
            short_title = re.sub(r"\s*终极复习讲义[：:]\s*", " · ", m_c.group(2)).strip() or title
        else:
            short_title = title
        i += 1

    while i < len(lines) and not lines[i].strip():
        i += 1
    while i < len(lines) and lines[i].startswith(">"):
        subtitle_lines.append(lines[i][1:].strip())
        i += 1

    body_out = [
        r"\vspace*{-6pt}",
        r"{\color{acadNavy}\hrule height 1.5pt}",
        r"\vspace{6pt}" if not cheatsheet else r"\vspace{3pt}",
        (r"{\sffamily\large\bfseries\color{acadNavy}" if cheatsheet else r"{\sffamily\LARGE\bfseries\color{acadNavy}") + convert_inline(title) + r"}",
    ]
    if subtitle_lines:
        body_out.append(r"\\[4pt]{\small\color{inkMuted}" if not cheatsheet else r"\\[2pt]{\scriptsize\color{inkMuted}")
        body_out.append(r"\\[2pt]".join(convert_inline(sl.rstrip(" ")) for sl in subtitle_lines if sl))
        body_out.append(r"}")
    body_out.extend([
        r"\vspace{5pt}" if not cheatsheet else r"\vspace{2pt}",
        r"{\color{ruleLight}\hrule height 0.6pt}",
        r"\vspace{6pt}" if not cheatsheet else r"\vspace{3pt}",
    ])

    def process_lines(block: list[str], start_idx: int = 0) -> list[str]:
        res: list[str] = []
        k = start_idx
        n = len(block)
        list_stack: list[tuple[str, int]] = []

        def close_lists(target_indent: int = -1):
            while list_stack and list_stack[-1][1] >= target_indent:
                env, _ = list_stack.pop()
                res.append(f"\\end{{{env}}}")

        while k < n:
            line = block[k]
            s = line.strip()

            if re.match(r"^-{3,}$", s):
                close_lists()
                k += 1
                continue
            if not s:
                k += 1
                continue

            if s.startswith("```mermaid"):
                close_lists()
                k += 1
                mlines = []
                while k < n and not block[k].strip().startswith("```"):
                    mlines.append(block[k])
                    k += 1
                k += 1
                if not cheatsheet:
                    res.append(render_mermaid_flowchart(mlines))
                continue

            if s.startswith("```"):
                close_lists()
                k += 1
                clines = []
                while k < n and not block[k].strip().startswith("```"):
                    clines.append(block[k])
                    k += 1
                k += 1
                res.append(r"\begin{codebox}")
                res.append(r"\begin{Verbatim}[fontsize=\footnotesize,breaklines=true,breakanywhere=true]")
                res.extend(clines)
                res.append(r"\end{Verbatim}")
                res.append(r"\end{codebox}")
                continue

            if s.startswith("$$"):
                if s.endswith("$$") and len(s) > 4:
                    res.append(r"\[" + "\n" + s[2:-2].strip() + "\n" + r"\]")
                    k += 1
                else:
                    mlines = []
                    first_rest = s[2:].strip()
                    if first_rest:
                        mlines.append(first_rest)
                    k += 1
                    while k < n:
                        cur = block[k].strip()
                        if cur.endswith("$$"):
                            last_part = cur[:-2].strip()
                            if last_part:
                                mlines.append(last_part)
                            k += 1
                            break
                        mlines.append(block[k])
                        k += 1
                    res.append(r"\[" + "\n" + "\n".join(mlines) + "\n" + r"\]")
                continue

            if s.startswith('<p align="center">'):
                close_lists()
                fig_block = [s]
                while k + 1 < n and "</p>" not in block[k]:
                    k += 1
                    fig_block.append(block[k].strip())
                k += 1
                joined = " ".join(fig_block)
                m_src = re.search(r'src="([^"]+)"', joined)
                m_w = re.search(r'width="(\d+)"', joined)
                m_sub = re.search(r"<sub>(.*?)</sub>", joined)
                m_alt = re.search(r'alt="([^"]*)"', joined)
                if m_src:
                    img_abs = image_name(m_src.group(1))
                    w_px = int(m_w.group(1)) if m_w else 460
                    w_frac = max(0.32, min(0.95, w_px / 720.0))
                    cap = m_sub.group(1) if m_sub else (m_alt.group(1) if m_alt else "")
                    res.append(f"\\docfig{{{img_abs}}}{{{w_frac:.2f}}}{{{convert_inline(cap)}}}")
                continue

            m_img = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)$", s)
            if m_img:
                close_lists()
                img_abs = image_name(m_img.group(2))
                res.append(f"\\docfig{{{img_abs}}}{{0.68}}{{{convert_inline(m_img.group(1))}}}")
                k += 1
                continue

            if s.startswith("## "):
                close_lists()
                if not cheatsheet:
                    j = k + 1
                    while j < n and not block[j].strip():
                        j += 1
                    if j < n and block[j].strip().startswith("### "):
                        res.append(r"\Needspace{16\baselineskip}")
                res.append(r"\section{" + convert_inline(s[3:].strip()) + "}")
                k += 1
                continue
            if s.startswith("### "):
                close_lists()
                res.append(r"\subsection{" + convert_inline(s[4:].strip()) + "}")
                k += 1
                continue
            if s.startswith("#### "):
                close_lists()
                htxt = s[5:].strip()
                if re.match(r"^(例\s*\d|例题|Example\s*\d)", htxt, re.I):
                    res.append(r"\exheader{" + convert_inline(htxt) + "}")
                else:
                    res.append(r"\subsubsection{" + convert_inline(htxt) + "}")
                k += 1
                continue

            if s.startswith(">"):
                close_lists()
                q_lines = []
                while k < n and block[k].strip().startswith(">"):
                    raw_q = block[k].strip()[1:]
                    q_lines.append(raw_q[1:] if raw_q.startswith(" ") else raw_q)
                    k += 1
                env = "notebox"
                if q_lines:
                    m_tag = re.match(r"^\[!(TIP|WARNING|IMPORTANT|NOTE)\]", q_lines[0].strip())
                    if m_tag:
                        q_lines = q_lines[1:]
                        env = {"TIP": "tipbox", "WARNING": "warnbox", "IMPORTANT": "impbox", "NOTE": "notebox"}[m_tag.group(1)]
                res.append(f"\\begin{{{env}}}")
                res.extend(process_lines(q_lines, 0))
                res.append(f"\\end{{{env}}}")
                continue

            if s.startswith("|") and k + 1 < n and re.match(r"^\|[\s:|-]+\|$", block[k + 1].strip()):
                close_lists()
                t_lines = []
                while k < n and block[k].strip().startswith("|"):
                    t_lines.append(block[k])
                    k += 1
                res.append(render_table(t_lines, cheatsheet=cheatsheet))
                continue

            m_ul = re.match(r"^(\s*)[-*]\s+(.*)$", line)
            m_ol = re.match(r"^(\s*)\d+\.\s+(.*)$", line)
            if m_ul or m_ol:
                m_l = m_ul or m_ol
                indent = len(m_l.group(1))
                env = "itemize" if m_ul else "enumerate"
                item_text = m_l.group(2)
                if not list_stack or indent > list_stack[-1][1]:
                    list_stack.append((env, indent))
                    res.append(f"\\begin{{{env}}}")
                elif indent < list_stack[-1][1]:
                    close_lists(indent + 1)
                    if not list_stack or list_stack[-1][0] != env:
                        close_lists(indent)
                        list_stack.append((env, indent))
                        res.append(f"\\begin{{{env}}}")
                elif list_stack[-1][0] != env:
                    old_env, _ = list_stack.pop()
                    res.append(f"\\end{{{old_env}}}")
                    list_stack.append((env, indent))
                    res.append(f"\\begin{{{env}}}")

                cont = [item_text]
                k += 1
                while k < n:
                    nxt = block[k]
                    ns = nxt.strip()
                    if not ns or re.match(r"^\s*([-*]|\d+\.)\s+", nxt) or ns.startswith(("$$", "#", ">", "|", "<p ", "```")):
                        break
                    if len(nxt) - len(nxt.lstrip()) >= indent + 2:
                        cont.append(ns)
                        k += 1
                    else:
                        break
                res.append(r"\item " + convert_inline(" ".join(c.rstrip() for c in cont)))
                continue

            # Indented prose following a display-math block inside a list item belongs to that
            # item; closing the list here would restart enumerate numbering (1,1,2 instead of 1,2,3).
            line_indent = len(line) - len(line.lstrip())
            if not (list_stack and line_indent >= list_stack[-1][1] + 2):
                close_lists()
            para = [s]
            prev_hb = line.endswith("  ")
            k += 1
            while k < n:
                raw_next = block[k]
                ns = raw_next.strip()
                if not ns or ns.startswith(("#", ">", "|", "$$", "```", "<p ", "---", "![")) or re.match(r"^([-*]|\d+\.)\s+", ns):
                    break
                para.append((r"\newline " + ns) if prev_hb else ns)
                prev_hb = raw_next.endswith("  ")
                k += 1
            converted = [
                (r"\par\vspace{1.5pt}" + "\n" + convert_inline(pl[len(r"\newline "):])) if pl.startswith(r"\newline ") else convert_inline(pl)
                for pl in para
            ]
            res.append(" ".join(converted) + "\n")

        close_lists()
        return res

    title_tex = "\n".join(body_out)
    content_tex = "\n".join(process_lines(lines, i))
    return detected_course, short_title, title_tex, content_tex


def render_preview_sheets(pdf_path: str, preview_dir: str) -> list[str]:
    from PIL import Image

    out = Path(preview_dir)
    out.mkdir(parents=True, exist_ok=True)
    for f in out.glob("*.png"):
        if re.fullmatch(r"(?:page-|sheet_)\d+\.png", f.name):
            f.unlink(missing_ok=True)
    subprocess.run(["pdftoppm", "-png", "-r", "110", pdf_path, str(out / "page")], check=True)
    pages = sorted(out.glob("page-*.png"))
    sheets = []
    cols, rows = 3, 2
    per = cols * rows
    for s in range(math.ceil(len(pages) / per)):
        chunk = pages[s * per : (s + 1) * per]
        imgs = [Image.open(p) for p in chunk]
        w, h = imgs[0].size
        tw, th = w // 2, h // 2
        cv = Image.new("RGB", (cols * tw + (cols + 1) * 10, rows * th + (rows + 1) * 10), (235, 235, 235))
        for idx, im in enumerate(imgs):
            r, c = divmod(idx, cols)
            cv.paste(im.resize((tw, th), Image.LANCZOS), (10 + c * (tw + 10), 10 + r * (th + 10)))
            im.close()
        sp = out / f"sheet_{s + 1}.png"
        cv.save(sp)
        sheets.append(str(sp))
    return sheets


def build_pdf(
    md_path: str,
    pdf_path: str | None = None,
    course_header: str | None = None,
    cheatsheet: bool = False,
    cols: int = 2,
    preview_dir: str | None = None,
    audit_only: bool = False,
) -> None:
    md_abs = os.path.abspath(md_path)
    base_dir = os.path.dirname(md_abs)
    if pdf_path is None:
        pdf_path = os.path.splitext(md_abs)[0] + ".pdf"

    md_text = Path(md_abs).read_text(encoding="utf-8-sig")
    audit = static_audit(md_text, base_dir)
    print(
        f"Static Audit: images={audit['images']}, links={audit['file_links']}, "
        f"$$={audit['display_math_delims']}, table_math_pipes={len(audit['table_math_pipe_lines'])}"
    )
    if audit["issues"]:
        for iss in audit["issues"]:
            print(f"  [AUDIT ERROR] {iss}")
        sys.exit(1)
    if audit_only:
        print("Audit OK (audit-only mode).")
        return

    if not shutil.which("xelatex"):
        print("WARN: xelatex not installed -> keeping Markdown only. Run sjtu-review preflight --repair.")
        sys.exit(2)

    assets = {}
    detected_course, short_title, title_tex, content_tex = parse_markdown_to_latex(
        md_text, base_dir, course_header=course_header, cheatsheet=cheatsheet, assets=assets
    )
    preamble = build_preamble(detected_course, cheatsheet=cheatsheet, cols=cols)
    if cheatsheet:
        doc_body = f"{title_tex}\n\\begin{{multicols*}}{{{cols}}}\n{content_tex}\n\\end{{multicols*}}\n"
    else:
        doc_body = f"{title_tex}\n{content_tex}\n"

    full_tex = (
        preamble
        + f"\n\\newcommand{{\\docshorttitle}}{{{escape_latex_prose(short_title)}}}\n"
        + "\\begin{document}\n"
        + doc_body
        + "\n\\end{document}\n"
    )

    tex_flags = []
    if os.name == "nt":
        version = subprocess.run(["xelatex", "--version"], capture_output=True, timeout=15)
        if b"miktex" in version.stdout.lower():
            tex_flags = ["--enable-installer" if os.getenv("SJTU_REVIEW_TEX_SETUP") == "1"
                         else "--disable-installer"]
    with tempfile.TemporaryDirectory(prefix="sjtu_review_pdf_") as tmp_dir:
        for src, name in assets.items():
            shutil.copyfile(src, Path(tmp_dir) / name)
        tex_file = os.path.join(tmp_dir, "doc.tex")
        Path(tex_file).write_text(full_tex, encoding="utf-8")
        tex_lines = full_tex.splitlines()

        for run in (1, 2):
            with subprocess.Popen(
                ["xelatex", *tex_flags, "-interaction=nonstopmode", "-halt-on-error", "doc.tex"],
                cwd=tmp_dir, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
            ) as proc:
                try:
                    output, _ = proc.communicate(timeout=420 if tex_flags else None)
                except subprocess.TimeoutExpired:
                    # MiKTeX can leave a font helper holding the log open.
                    subprocess.run(["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                                   capture_output=True, timeout=15)
                    proc.kill()
                    output, _ = proc.communicate()
                    print(output[-1500:])
                    raise SystemExit("XeLaTeX 超时，请检查最后加载的字体和宏包。")
            if proc.returncode != 0:
                err_tex = os.path.splitext(md_abs)[0] + "_debug.tex"
                shutil.copy(tex_file, err_tex)
                print(f"XeLaTeX failed on run {run}! Debug tex saved to: {err_tex}")
                print("\n".join(output.splitlines()[-40:]))
                sys.exit(1)

        # Keep any previous PDF intact if a viewer has locked the destination.
        with tempfile.NamedTemporaryFile(dir=Path(pdf_path).parent, delete=False) as out:
            pending = Path(out.name)
        try:
            shutil.copyfile(Path(tmp_dir) / "doc.pdf", pending)
            pending.replace(pdf_path)
        except PermissionError as exc:
            raise SystemExit(f"无法写入 {pdf_path}，请关闭占用 PDF 的程序并检查目录权限。") from exc
        finally:
            pending.unlink(missing_ok=True)
        log_text = Path(tmp_dir, "doc.log").read_text(encoding="utf-8", errors="ignore")
        overfulls = re.findall(r"Overfull \\hbox \(([\d.]+)pt too wide\)[^\n]*lines? (\d+)", log_text)

    print(f"SUCCESS: {pdf_path}")
    sig_ov = [(float(pt), int(ln)) for pt, ln in overfulls if float(pt) >= 5.0]
    print(f"Overfull hbox (>=5pt): {len(sig_ov)} (total warnings: {len(overfulls)})")
    for pt, ln in sig_ov[:10]:
        ctx = tex_lines[ln - 1].strip()[:100] if 1 <= ln <= len(tex_lines) else ""
        print(f"  +{pt:.1f}pt @tex:{ln} -> {ctx}")

    if preview_dir:
        sheets = render_preview_sheets(pdf_path, preview_dir)
        print(f"Preview sheets ({len(sheets)}): {', '.join(sheets)}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Compile review chapter Markdown to Two-Tone Scholarly PDF.")
    ap.add_argument("markdown", help="Path to Markdown file")
    ap.add_argument("-o", "--output", help="Optional output PDF path")
    ap.add_argument("--course-header", help="Override left page header (auto-detected from H1 by default)")
    ap.add_argument("--cheatsheet", action="store_true", help="Compile as compact landscape multi-column A4 Exam Cheat Sheet")
    ap.add_argument("--cols", type=int, default=2, choices=[2, 3], help="Column count in --cheatsheet mode (default 2)")
    ap.add_argument("--preview-dir", help="Optional dir to render 3x2 contact sheets for lightweight visual QA")
    ap.add_argument("--audit-only", action="store_true", help="Run static pre-audit only without XeLaTeX")
    args = ap.parse_args()

    build_pdf(
        args.markdown,
        pdf_path=args.output,
        course_header=args.course_header,
        cheatsheet=args.cheatsheet,
        cols=args.cols,
        preview_dir=args.preview_dir,
        audit_only=args.audit_only,
    )


if __name__ == "__main__":
    main()
