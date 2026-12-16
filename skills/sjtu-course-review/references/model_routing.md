# 模型路由、额度估算与低额度省流协议

## 1. 分层模型路由与用量估算

- **Tier 0（本地脚本，0 Token）**：采集、预处理、截帧、对齐、门禁（`check-coverage` / `check-handout`）、切片、裁图与 PDF 编译全部本地运行，不调用模型。
- **Tier 1（单节提取模型，1 节 = 1 独立 Worker）**：Step 3 逐节零丢失提取。使用宿主支持的高性价比图文模型（严禁把旗舰顶级档浪费在逐节提取上）。
- **Tier 2（主力模型，分章隔离）**：Step 4 全局考纲综合、Step 5 分章终极讲义编写、跨节勘误裁决与 Step 6 编译排错。主会话只收路径、计数和疑点，严禁把全学期字幕/底稿贴进主会话。

### 各宿主默认模型与思考强度（按当前运行宿主自动匹配）

- **OpenAI GPT / Codex 宿主（已确定默认方案，非用户要求不得改用更贵的 Astra 系列）**：

| 阶段 | 默认模型 | 思考强度（Reasoning Effort） | 说明 |
| --- | --- | :---: | --- |
| **Step 3（逐节零丢失提取）** | **`GPT-6.1 Terra`** | **`low`** | 专攻高精度读 2×2 PPT 公式图与粉笔板书，一次过门禁零返工；锁 `low` 控思考消耗（仅当宿主无此模型时再按宿主可用轻中档回退） |
| **Step 4（全课主线与三色考纲）** | **`GPT-6.2 Sol`** | **`medium`** | 跨周归并、核对前后口径冲突与章节映射 |
| **Step 5（分章终极复习讲义）** | **`GPT-6.2 Sol`** | 常规章 **`medium`** / 硬核数学难章 **`high`** | 正向教材级编写与严谨推导（不开 `xhigh`，数值验算交由 Python 脚本） |
| **Step 6（PDF 排错与 1 轮 3×2 预览抽查）** | **`GPT-6.2 Sol`** | **`low`** | 与 Step 5 同模型低思考一轮收尾，修 `Overfull \hbox` 与检查分页，禁止多轮反复审图 |

- **其他宿主（Gemini / Claude 等）**：Step 3 优先用高配额轻量视觉模型（如 Gemini Flash / Claude Haiku），Step 4–6 使用对应主力模型（如 Gemini Pro / Claude Sonnet/Opus）；**绝不跨平台硬调宿主不存在的模型名**。

- **大任务自动估算**：批量调用模型前先执行 `sjtu-review estimate --course-dir D --task <full|extract|quick|exam|summary|chapter> [--dates ...] [--chapters N]`，报告本次范围、新增 Token 区间、有依据的整窗占比与已知剩余额度后直接继续（用户明确只估算、先确认或设预算上限时除外；严禁自动开启额外付费）。
  - **Codex**：默认加 `--codex-session`，仅读当前 `CODEX_THREAD_ID` 线程用量事件，按同模型、推理档位、套餐及重置窗口内的用量差校准（窗口失效、变化 <2% 或样本 <1000 Token 时不推算）。
  - **Google AI Pro / Antigravity 或无日志宿主**：用同一窗口、同一模型样板前后面板差校准，如 `--plan gemini-pro --model flash --window baseline --sample-tokens 20000 --sample-percent 5 --remaining 77 --remember`（课程内 30 天有效）。无样本时只报 Token，无需等待校准。

## 2. 低额度 / 预算吃紧省流协议（Low-Quota Protocol）

当用户的订阅额度（如 Codex Plus 5 小时/周额度）吃紧时，严格按以下 4 条把单章实耗压低 **60%–75%**（同时**绝不牺牲** 12 KB/110 行零丢失质量底线）：

1. **小章试跑**：首次试用优先选 **1 周（2–3 节）的独立小章**（如泊松过程、布朗运动），不要一上来就拿 8 节 2 份 PPT 的超大第一章试水。
2. **文字优先滤图（`--garbled-only`）**：
   - 运行 `sjtu-review audit build-period-bundle --course-dir D --pending --save --garbled-only`，对于现代 UTF-8 PowerPoint/Word 导出 PDF，只把含 PUA 符号乱码或纯图的页面发给视觉模型，纯文本页直接读 `canvas_text/*.txt`，可省 **70%–80%** 视觉 Token。
   - **诚实边界**：遇到传统 LaTeX Beamer Type1 字体乱码 PDF（`pdftotext` 输出 `A^‘ÅL§` 等乱码），脚本会自动识别并保留标准 2×2 `sheet_*.png`，不可盲跳图片。
3. **一次过门禁，杜绝返工死循环**：Step 3 一次按 12 KB+ 与板书 LaTeX 标准写到位，Step 5 编译前先跑 0-Token `check-handout` 扫清全部结构与黑底图问题，彻底消灭 `repair.py`/`refine.py`/`print.py` 和多轮重写。
4. **单轮视觉 QA**：PDF 编译后只做 **1 轮** 3×2 预览抽查与排错（GPT 宿主用 `GPT-6.2 Sol` 的 `low` 档，其他宿主用轻量视觉，严禁高思考反复审图 5–6 轮）。

## 3. 三阶段分工与跨模型接力方案（省 80%+ 旗舰额度！）

因为本 Skill 的全部中间产物（`cleaned/`、`frames/`、`period_notes/*_lossless.md`、`highlights.jsonl`、`ChXX_checklist.md`）均以纯文本 Markdown/JSON 落盘在课程目录 `D` 中，用户可随时按 **3 个独立阶段**拆分执行，或在不同 AI 宿主/模型间无缝接力（与「试做一章」只跑单章几节课互不冲突）：

| 可选阶段模式 | 包含步骤 | 推荐执行模型 | 额度消耗与停止点 | 落盘交接产物 |
|---|---|---|---|---|
| **阶段一：仅准备资料** | Step 0–2（采集/预处理/截帧对齐） | 本地 0-Token 脚本 | **0%**；完成后即停，不调模型 | `cleaned/`, `ppt_sheets/`, `frames/`, `alignment/` |
| **阶段二：全课建底稿库** | Step 0–3（全学期逐节 20–40 KB 底稿 + `check-coverage` + `audit index`） | 廉价/高配额轻量模型（如 **Gemini Flash**） | 重体力活全由轻量模型承担；全部底稿过门禁后即停，不写讲义 | `period_notes/*_lossless.md`, `slices/highlights.jsonl`, `DASHBOARD.md` |
| **阶段三：接力写考纲与讲义** | Step 4–6（全课考纲 + 分章教材级讲义 + PDF）或仅单章 Step 5–6 | **GPT / Codex / Pro 旗舰模型**（开干净新对话直接接手！） | 跳过 Step 0–3；`estimate --task full` 会自动只估剩余 Step 4–6（约 **~3%–5% / 章**） | `01_总览与考纲/`, `02_终极复习讲义/ChXX_*.{md,pdf}` |

**推荐整学期接力操作**：
1. 在轻量模型里说：「用 `sjtu-course-review` 先把《课程名》整学期所有课的前三步（Step 0–3）跑完并过 `check-coverage` 落盘，先不写讲义。」
2. 跑完后直接复制 `DASHBOARD.md` 里自动生成的接力指令，切到 GPT/Codex/Pro 开一个**干净的新对话**发出去：
   > 「课程目录 `<D>` 的前三步底稿已全部核验落盘（跳过 Step 0–3），请严格按 `sjtu-course-review` 的 `stage4_summary_spec.md` 与 `stage5_handout_spec.md` 接力生成全课考纲与分章终极复习讲义（或：只写第 X 章讲义），编译前必过 `check-handout`。」
