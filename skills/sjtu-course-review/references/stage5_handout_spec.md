# Step 5 & 6 Specification: Ultimate Chapter Handouts (MD + Two-Tone PDF) & Exam Cheat Sheet

> **Execution Tier**: **1 Chapter = 1 Isolated Tier-2 Subagent / Fresh Context** (NEVER write multiple chapters in the main orchestrator conversation!).
> **Visual QA Tier**: **Tier 1 (Lightweight Vision)** inspects the 3×2 PDF preview contact sheets (or flagged pages on single-model hosts).
> **Default Output**: Every chapter outputs **both** `02_终极复习讲义/ChXX_<章名>_终极复习讲义.md` **and** `02_终极复习讲义/ChXX_<章名>_终极复习讲义.pdf` (restrained two-tone scholarly print aesthetic).

---

## 1. Step 5.1 — Generate Chapter Input Package & Coverage Checklist (0 Token)

Run before invoking the Chapter Subagent:

```bash
sjtu-review audit slice-chapter \
  --course-dir "<COURSE_DIR>" \
  --chapter "Ch01" \
  --periods "2026-09-23_p11,2026-09-23_p12,2026-09-23_p13" \
  --ppt-tags "ch0,ch1" \
  --assignments "Assignment1" \
  [--is-first-chapter]
```

初读 ChXX_checklist.md、manifest 和全局考纲中本章及全课相关行（包括后续复习课与公告）。底稿、原图和作业按需精查。不要将全部单节底稿重复读入。旧版目录用 CLI 实际路径。

## 2. 适合自学的精炼讲义

- 第一章开篇用简短的课程全景与备考总纲介绍考核、规则、全课主线、先修与易错点。没有证据的内容标明未知或省略。
- 按知识依赖组织章节。章首给出路线图与考情，分列“老师考试口径”和“学习优先级”。以最新经核验的考纲为准，不升级确定性，不把板书停留、必会或课堂跳过写成必考或不考。保留适用范围与冲突。
- 每个难点先找到学生卡在哪里。教师讲法好就压缩保留提问、直觉或类比。AI 有更短、更准确的解释时可替换，并补足前提或反例，明确哪些是补充，不能伪造老师引文。普通知识点一句话讲清即可，不强行套模板。
- 示例：读出 $1/(s+3)$ 的时间常数，先问“3 还是 1/3？”，分母常数项化成 1 即得 $T=1/3$。直觉是 T 越大响应越慢。AI 补充可用“一阶零初值阶跃经过一个 T 完成最终变化的约 63%”。
- 正文只放最有代表性的讲练题和课堂独有方法。必要的长推导、完整作业解答、同类题放详细讲练附录或链接已有原题和底稿。用户要求全解时逐题给出，计算用 Python 验算。未核实的疑似笔误不能列为已确认。
- 章末固定附 **考前 5 分钟速查卡与勘误溯源**，包括核心决策、条件和易错点。正文少放时间戳，章末按考点关联具体课次、时间和文件。

### C. Essential Visual Integration (`crop_figure.py`)
- 凡纯文字难以直观表达的地方——**核心概念示意图、物理模型、电路/方框图、几何直观图、例题/作业题干原图、关键黑板图**——必须从 `_pages/`、课本、DOCX 提取原图或黑板图中精准截取高清配图。
- 始终通过 `sjtu-review crop --spec <plan.json> --verify-sheet /tmp/verify_chXX.png` 裁切（自动白边裁剪 + 透明 PNG 白底保护，永不出现黑底！），用视觉检查 `/tmp/verify_chXX.png` 确认无切字、无残留杂边后删除临时验证图。
- Markdown 嵌入语法（兼容 GitHub Markdown 与 `build_chapter_pdf.py`）：
  ```html
  <p align="center">
    <img src="assets/chXX/fig01_name.png" width="460" alt="简短说明"><br>
    <sub>图 1：通俗图注（说明看图要点）</sub>
  </p>
  ```

### D. Mandatory Python Math Verification
- 对本章所有计算例题、矩阵变换、特征值、概率/优化数值结果及未讲评作业解答，在沙盒内运行纯 Python 脚本（如 `fractions.Fraction`）逐题验算，核对计算结果和疑似 PPT/教材印刷勘误。

### E. 编译前核对

逐一比照清单和实际正文、附录或来源链接，确认后把对应 `- [ ]` 改为 `- [x]`，保留编号。重复项可映射到同一处。无关条目写明原因。禁止无审核批量勾选。运行 `sjtu-review audit check-chapter --course-dir D --chapter Ch01`。材料变化时先重切，复核新增项和冲突项。此命令核验清单状态与索引新鲜度，语义须由作者确认。

## 3. Step 6 — Two-Tone Scholarly PDF Compilation & Lightweight Visual QA

编译前确认安装时的 PDF 测试通过，环境变化时可运行 `sjtu-review preflight --offline --test-pdf`。无法编译时先交付 Markdown。缺 Poppler 或 Pillow 时省略 `--preview-dir`，注明无法检查预览。编译本身离线运行。

```bash
sjtu-review pdf \
  "<COURSE_DIR>/02_终极复习讲义/ChXX_<章名>_终极复习讲义.md" \
  --preview-dir "/tmp/chXX_preview"
```

1. **Check 0-Token Static Audit & Overfull `\hbox`**:
   - Fix any missing image/link or unbalanced `$$`.
   - For any `Overfull \hbox >= 8pt` (e.g., wide matrices/equations): wrap in `\begin{aligned}...\end{aligned}` or tighten table column phrasing; avoid raw `|` norms inside Markdown table cells (prefer `\lvert`/`\rvert`, `\lVert`/`\rVert`).
2. **Lightweight Visual Page Check (Tier 1)**:
   - Inspect affected or complex pages in `/tmp/chXX_preview/sheet_*.png` (3×2 contact sheets) to catch orphan headings, caption/figure splits across pages, cramped table columns, or clipping.
   - Recompile until clean, then delete `/tmp/chXX_preview/`.
3. **Refresh Dashboard & Return Concise Receipt**:
   - Run `audit_and_slice.py refresh-dashboard --course-dir "<COURSE_DIR>"`.
   - Subagent returns ONLY a short 5–8 line receipt (MD path, PDF path, page count, verified example/figure count, errata count) to the main orchestrator.

---

## 4. Step 7 — Exam Cheat Sheet（「一页纸 / 速查卡」）Mode

When the user asks for a **考前一页纸 / Cheat Sheet**:
1. Extract ONLY each chapter's 「考前 5 分钟速查卡」 + `02_课程考情_三色考纲_做题捷径与勘误总表.md` high-priority formulas & traps (0 need to re-read full transcripts!).
2. Write ultra-compact Markdown to `03_考前速查与一页纸/<课程代码>_考前一页纸速查卡.md` (short bullets, compact inline/display math, 2-col tables).
3. Compile via:
   ```bash
   sjtu-review pdf \
     "<COURSE_DIR>/03_考前速查与一页纸/<课程代码>_考前一页纸速查卡.md" \
     --cheatsheet --cols 2 \
     --preview-dir "/tmp/cheatsheet_preview"
   ```
   (Use `--cols 3` for denser formula-heavy courses; inspect preview sheets to ensure it fits neatly on 1–2 A4 landscape pages front-and-back.)
