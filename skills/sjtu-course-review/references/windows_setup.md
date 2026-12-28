# Windows x64 安装与维护

把仓库放在固定的本地目录。用普通用户的 PowerShell 在仓库根目录运行下列命令。首次默认完整安装，验收不需要学生账号。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\install.ps1
```

| 组件 | 首次处理 |
| --- | --- |
| Python | 查找 3.9+ x64，缺少时用 [WinGet 用户安装](https://learn.microsoft.com/en-us/windows/package-manager/winget/install) 尝试安装 3.12。用独立 venv 装 Pillow，已有 FFmpeg 可用时跳过 imageio-ffmpeg。验证生成视频帧。 |
| Poppler | 复用 pdftotext、pdftoppm、pdfimages，否则下载 [Windows 构建](https://github.com/oschwartz10612/poppler-windows/releases/tag/v26.09.0-0)，核对 SHA-256 后私有解压。保留 PDF 文字、页面渲染和图片检查能力。 |
| Canvas | 复用 Git、Node.js 20+ 和可识别的 CLI。缺少时用 WinGet 补 Git，按需校验并解压 [Node.js](https://nodejs.org/dist/v22.24.0/)，在私有目录构建固定提交的 [Canvas CLI](https://github.com/Uniseem/sjtu-canvas-mcp/tree/a99b3a8f4e12cf065f0fbe0ccf863a11fd64da63)。只检查帮助命令。登录由本人完成。 |
| 讲义 | 复用 XeLaTeX，缺少时用 WinGet 尝试安装 MiKTeX。仅安装与修复时允许 [MiKTeX 自动补包](https://docs.miktex.org/manual/miktex.html)。试编译普通讲义与双栏速查卡，验证中文、公式、图片和表格，关闭补包后复验。 |

安装前会显示可用空间。TeX 和字体的下载、占用随已有环境而变。小空间环境可主动传 `-NoPdf` 跳过编译器，仍安装 Poppler。`-NoCanvas` 跳过采集组件。`-Minimal` 需要已有 Python，仅创建启动环境并注册 Skill。`-AllAgents` 注册全部支持的 Agent，默认注册通用入口及已检测到的 Agent。

## 安装后的变化

- 默认目录为 `%USERPROFILE%\.sjtu-course-review`，包含 `bin`、`venv`、`tools` 和安装记录 `install-state.json`。私有工具目录只对命令进程可见。WinGet 安装的软件由各自安装程序独立管理。请把课程保存在默认的 `%USERPROFILE%\final_review` 或其他独立目录。
- 默认追加用户 PATH 的一项，传 `-NoPath` 可跳过。新终端未识别命令时，用 `& "$HOME\.sjtu-course-review\bin\sjtu-review.cmd" preflight --offline`。自定义 `SJTU_COURSE_REVIEW_HOME` 时使用实际路径，安装、修复、卸载保持一致。
- Skill 优先使用目录联接，失败时复制。更新时只刷新没有本地改动的受管副本。遇到同名目录会保留原件，请核对后再重试。
- 缺少 WinGet 时可自行安装 Python、Git 和 MiKTeX 后重跑安装脚本。某项失败会继续其他步骤并列出缺口。运行 `sjtu-review preflight --repair` 补装并复测，沿用之前的跳过选项。要恢复默认完整安装，重新运行无参数安装脚本。若入口已损坏，直接重跑原安装命令。
- 登录后用 `sjtu-review preflight` 检查课程连接。用 `sjtu-review update` 更新代码，用 `sjtu-review preflight --offline --test-pdf` 单独复验。PDF 写入失败时先关闭占用它的阅读器。
- 从原仓库运行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\uninstall.ps1`，按安装记录移除入口、受管联接或未改动副本、私有环境与本项目添加的 PATH 项。不要在私有工具目录中保存个人文件。共享软件、仓库、偏好、登录数据和课程保留。
