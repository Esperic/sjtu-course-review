# sjtu-course-review

## 为什么做这个项目

本项目通过[Uniseem/sjtu-canvas-mcp](https://github.com/Uniseem/sjtu-canvas-mcp) 接口获取canvas中课程的回放字幕、所有课程文件和平时作业，并自动提取关键板书和投屏，最终整理成**分章复习讲义、考试重点清单和考前一页纸**。

- **难点讲解**　保留老师讲得好的类比和推导思路，用简明的语言讲清“为什么”。
- **考试提示**　区分必考、可能考、不考和掌握要求，标出题型、易错点和扣分提醒。
- **课件外补充**　提取板书推导、口头纠错、解题捷径和助教演示的解法。

整理过程中，AI 会先逐节对照字幕、课件、板书和投屏，再结合作业与公告核对考点，最后按章节合并成讲义。重要提示附上课次和时间，方便回看原话。

## 一句话安装

把下面这句话复制给 Codex、Claude Code、Cursor 或 Antigravity。

```text
请从 https://github.com/Esperic/sjtu-course-review.git 安装这个 Skill，按 README 自动补齐依赖并试编译中文 PDF，需要时引导我扫码登录交大课堂。
```

首次登录需要本人扫码。安装器会检查已有依赖，缺什么补什么，并用包含中文、公式、表格和图片的讲义试编译。首次安装 LaTeX 可能需要较多下载空间和管理员权限。暂时装不了也能先用 Markdown。

## 怎么用

### 第一次用建议先试做第一章

把课程名换成你的课，直接发给 AI。

> 用 sjtu-course-review 帮我试做《现代控制理论》第一章的复习讲义。

试用版只覆盖本次查阅的材料。如有需要调整的方面就反馈给AI，觉得合适就说「沿用这个风格，继续整理整学期，复用第一章已有的内容」。

建议继续阅读**其他常用指令**和**生成的课程目录**部分

### 其他常用指令

| 想做什么 | 可以直接这样说 |
| --- | --- |
| 整理整学期 | 用 sjtu-course-review 整理这学期的《现代控制理论》，给我一份考纲和分章复习讲义。 |
| 继续上次进度 | 继续《现代控制理论》，从上次停下的地方接着写。 |
| 只看考试重点 | 把这学期老师提过的考试范围、题型、暗示和扣分点都找出来，附原话和时间，先不写讲义。 |
| 补一堂课或一周 | 我 11 月 25 日缺了三节课，结合板书讲讲当天的难点和 PPT 没写的内容。 |
| 讲透一个难点 | 我看不懂状态空间和框图怎么互转。老师是怎么讲的？用一道例题带我做一遍。 |
| 查老师原话 | 老师说降维观测器不考，还是只说不用背公式？把前后几句和时间找出来。 |
| 更新已有讲义 | 刚上完第 14 周和期末复习课，把新划的重点补回前面对应的章节。 |
| 指定章节或详解 | 只写第三章，正文精炼一点，把作业逐题解答和验算放到附录。 |
| 考前速查 | 把核心公式、适用条件和最容易丢分的地方排成一张 A4 双栏 PDF。 |
| 快速扫一遍考点 | 时间紧，先从字幕里的考试提示和公告筛一遍，标出还要核实的地方。 |
| 补充群通知、真题或教材 | 我把群截图和往年卷放进 extra_materials 了，更新考纲，区分今年通知和往年题型。 |
| 先试一周 | 先做第一周，让我看看讲义详略和板书清晰度。 |
| 查点名记录 | 帮我查一下这学期哪些课点过名，列出对应的回放时间。 |
| 只估算用量 | 估一下整理整学期要用多少 Token、占我 Codex Plus 的 5 小时额度多少，这次先不执行。 |

要尽量找全隐含提示，选“只看考试重点”，会逐节阅读并复用已核对的底稿。“快速扫一遍”更省用量，但可能漏掉没说出关键词的暗示。

**大任务会先报预计用量，然后自动继续执行，无需回复确认。** 整理整学期、批量补课或写讲义时，Agent 会先根据本次范围估算新增 Token。有可靠样本时还会报告订阅额度占比和可用的剩余额度。样本不足时只报 Token，照常继续。如果只想看预算，直接说“只估算，先不执行”。

## 生成的课程目录

默认每门课一个文件夹。**先打开 `DASHBOARD.md`**，就能看到进度、成品链接和待核对的内容。只做部分任务时，对应目录里只会有这次需要的成品。

```text
~/final_review/<课程目录>/
├── DASHBOARD.md
├── 01_总览与考纲/         # 全学期主线、章节映射、考试范围、捷径与勘误
├── 02_终极复习讲义/       # 分章 Markdown、PDF 和配图
├── 03_考前速查与一页纸/   # 考前速查卡
├── extra_materials/      # 把群通知截图、真题、教材等补充资料放在这里
└── _cache/               # 课件、字幕、截帧、单节底稿、索引与续跑状态
```

保留 `_cache/`，以后查原话、补新课和跨对话续写都要用到它。

---

## 手动安装与卸载

支持 Ubuntu / Debian（APT）和已安装 Homebrew 的 macOS。已有本地仓库时，进入仓库根目录，从第三行开始执行。

```bash
git clone https://github.com/Esperic/sjtu-course-review.git
cd sjtu-course-review
bash scripts/install.sh --local
export PATH="$HOME/.local/bin:$PATH"
sjtu-review preflight
```

首次克隆需要 Git，也可下载源码后解压。安装器会将 CLI 和 Skill 链接到本地仓库，请保留该目录。需要登录时运行 `sjtu-canvas login`，扫码后再运行 `sjtu-review preflight`。

### 自动安装与检查

| 组件 | 安装器的处理方式 |
| --- | --- |
| Python 与图片、视频工具 | 检查 Python 3.9+、Pillow 和 FFmpeg。缺 Python 库时使用专用虚拟环境，已有 FFmpeg 时跳过 imageio-ffmpeg。 |
| 课程采集 | 缺少 sjtu-canvas 时检查 Git、curl、Node.js 20+ 和 npm 或 pnpm，再调用上游安装脚本。系统软件源中的 Node.js 版本过旧时会提示升级。 |
| PDF 课件 | 补装 Poppler，用于提取文字、渲染页面与预览。 |
| PDF 讲义 | 检查 XeLaTeX、中文字体和模板宏包，试编译失败时尝试修复并复测。Linux 使用 TeX Live 和 Noto CJK，macOS 优先修复已有 TeX Live，否则安装 [MacTeX 无 GUI 版](https://formulae.brew.sh/cask/mactex-no-gui)。 |

需要管理员权限时由系统提示。无交互终端无法输入密码时，可以稍后在本机终端重新运行 `bash scripts/install.sh --local`。不要用 sudo 运行整个脚本。随时可用 `sjtu-review preflight --offline --test-pdf` 独立验证编译，测试文件会自动清理。

可按需在安装命令后追加选项。

- `--no-pdf` 跳过 LaTeX 安装和试编译，保留 PDF 课件读取。
- `--no-sudo` 跳过需要管理员权限的系统安装。仍可安装用户级依赖。
- `--no-canvas` 跳过课程采集工具安装。
- `--minimal` 仅注册 CLI 与 Skill，要求已有 Python 3.9+。
- `--all-agents` 为所有支持的 Agent 注册 Skill。

### 卸载

在仓库根目录执行 `bash scripts/uninstall.sh`。脚本移除命令和 Skill 的链接，以及安装器管理的仓库副本。课程目录、个人偏好和已安装的依赖会保留。

## 给 Agent 的执行说明

### 安装

1. 已有本地仓库就直接使用。否则从 `https://github.com/Esperic/sjtu-course-review.git` 克隆到固定目录，再从仓库根目录执行 `bash scripts/install.sh --local`。只在缺少系统依赖时申请对应的管理员权限。
2. 用 `sjtu-canvas status --classroom` 检查登录，必要时引导用户扫码。不要读取或输出凭证。
3. 运行 `sjtu-review preflight`，结合安装器的 PDF 试编译结果，分别报告课程采集、课件读取、Markdown 和 PDF 是否可用。缺少可选工具时说明影响，继续完成可用部分。

### 任务预算

先读 [SKILL.md](skills/sjtu-course-review/SKILL.md)。大任务在获得课程索引后、批量调用模型前执行 `sjtu-review estimate`，按实际任务范围输出简短预估，然后直接继续。续跑只估剩余工作，明确要求只估算时不生成内容。不得自动购买额度或开启付费超额用量。

- **Codex** 使用 `--codex-session`，根据当前线程同一模型、推理档位和重置窗口的本地用量变化，分别估算可用的 5 小时和每周额度。
- **Google AI Pro / Antigravity 等** 使用同模型、同一窗口内样板任务的 Token 数和额度变化校准。没有样本时跳过百分比估算，无需等待用户提供数据。
- 百分比以整个额度窗口为分母。缓存、推理强度、图片和并发任务都会影响结果。分阶段使用不同模型时分别估算。参数与校准示例见[模型与预算](skills/sjtu-course-review/references/model_routing.md)。

## Skill 如何整理一门课

| 阶段 | 处理方式 |
| --- | --- |
| 采集与预处理 | 同步 Canvas 和交大课堂资料，本地解析 PDF、DOCX，给字幕分段编号，筛出考试提示候选。 |
| 对照课堂画面 | 将投屏与课件页对齐，保留可用的板书和课件以外的画面。 |
| [逐节提取](skills/sjtu-course-review/references/stage3_extraction_spec.md) | 每节完整阅读一次，记录难点讲法与口头补充。逐条核对候选，检查遗漏课次、段落、引文和图片引用。 |
| [全课综合](skills/sjtu-course-review/references/stage4_summary_spec.md) | 按主题合并重复信息，核对前后口径，把复习课的提示关联到原章节。 |
| [讲义与速查卡](skills/sjtu-course-review/references/stage5_handout_spec.md) | 按章读取相关材料，把最有帮助的解释和代表例题放进正文，长推导与详细讲练按需展开。核对清单后编译 PDF。 |

本地脚本负责资料处理、索引和检查，AI 负责理解课堂、判断语境和编写讲义。自动检查能发现材料缺口，无法保证字幕准确或每条暗示都被识别。关键考试范围有疑问时，应回看原话和最新正式通知。

## 其他说明

- 旧课程可用 `sjtu-review audit index --course-dir <课程目录>` 建立索引。旧格式底稿需核对后再参与全课汇总，重新预处理前请备份手工修改过的缓存。
- 离线测试使用 `python3 -B -m unittest discover -s tests`。
- 课程采集依赖 [Uniseem/sjtu-canvas-mcp](https://github.com/Uniseem/sjtu-canvas-mcp)。本项目采用 [MIT 许可](LICENSE)。请勿公开上传课程录像、字幕、受版权保护的课件或个人信息。
