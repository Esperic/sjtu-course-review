"""Per-user Windows setup. PowerShell only bootstraps Python; no shell interpolation of paths."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/sjtu-course-review"
sys.path.insert(0, str(SKILL / "scripts"))
from _platform import install_home
from _common import save_json_atomic

HOME = install_home().resolve()
STATE = HOME / "install-state.json"
BIN = HOME / "bin"
PY = HOME / "venv/Scripts/python.exe"
USER = Path.home()
AGENTS = (".agents/skills", ".gemini/config/skills", ".claude/skills", ".cursor/skills")
NODE = ("https://nodejs.org/dist/v22.24.0/node-v22.24.0-win-x64.zip",
        "4263b6f719b291ceec663d4416100e745429f3981e76eb97d362409e635e3366")
POPPLER = ("https://github.com/oschwartz10612/poppler-windows/releases/download/"
           "v26.09.0-0/Release-26.09.0-0.zip",
           "7a6f256a0ddf7536182246a5733331bf4677cbcc34f4663774947ad34556c8d0")
CANVAS_REV = "a99b3a8f4e12cf065f0fbe0ccf863a11fd64da63"
TOOLS = ("venv", "tools/node", "tools/poppler", "tools/canvas")
STUBS = ("sjtu-review.cmd", "sjtu-canvas.cmd", "launch.py")


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run(*cmd, cwd=None, timeout=900, capture=False):
    """Never persist child output (npm or Git may contain user data)."""
    result = subprocess.run(list(map(str, cmd)), cwd=cwd, timeout=timeout,
                            capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode:
        tail = (result.stderr or result.stdout).strip().splitlines()
        if len(tail) > 7:
            tail = tail[:5] + tail[-2:]
        raise RuntimeError(f"{Path(cmd[0]).name} ({result.returncode}) " + " ".join(tail)[:450])
    if capture:
        return result.stdout.strip()


def usable(*cmd, cwd=None):
    try:
        run(*cmd, cwd=cwd, timeout=25)
        return True
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return False


def winget(package):
    run("winget.exe", "install", "--id", package, "--exact", "--source", "winget",
        "--scope", "user", "--silent", "--disable-interactivity",
        "--accept-source-agreements", "--accept-package-agreements", timeout=1800)


def is_link(p):
    return p.is_symlink() or bool(getattr(p.lstat(), "st_file_attributes", 0)
                                  & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def tree_id(folder):
    files = {}
    for base, dirs, names in os.walk(folder):
        for name in dirs + names:
            p = Path(base) / name
            if is_link(p):
                raise RuntimeError(f"跳过包含链接的副本 {p}")
        for name in names:
            p = Path(base) / name
            files[p.relative_to(folder).as_posix()] = sha(p)
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def set_path(add):
    """Append/remove just our own entry; preserve REG_EXPAND_SZ and unrelated edits."""
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, "Environment", 0,
                            winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value, kind = "", winreg.REG_EXPAND_SZ
        entries = value.split(";") if value else []
        matches = [i for i, v in enumerate(entries) if Path(os.path.expandvars(v)) == BIN]
        if add and not matches:
            entries.append(str(BIN))
        elif not add and matches:
            entries.pop(matches[-1])
        else:
            return False
        winreg.SetValueEx(key, "Path", 0, kind, ";".join(entries))
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, ctypes.c_wchar_p("Environment"), 2, 2000, None)
    return True


def register(state, parent):
    target = USER / parent / "sjtu-course-review"
    target.parent.mkdir(parents=True, exist_ok=True)
    current = state["agents"].get(parent)
    if os.path.lexists(target):
        if is_link(target) and target.resolve() == SKILL:
            return
        if not current or current == "junction" or is_link(target) or tree_id(target) != current:
            raise RuntimeError(f"保留已有目录或用户修改 {target}")
        # Refresh only a verified unmodified fallback copy.
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            new = Path(tmp) / "new"
            shutil.copytree(SKILL, new, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            target.rename(Path(tmp) / "previous")
            try:
                new.rename(target)
            except OSError:
                (Path(tmp) / "previous").rename(target)
                raise
        state["agents"][parent] = tree_id(target)
        return
    os.environ.update(REVIEW_TARGET=str(target), REVIEW_SOURCE=str(SKILL))
    try:
        run("powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            "$ErrorActionPreference='Stop'; New-Item -ItemType Junction "
            "-Path $env:REVIEW_TARGET -Target $env:REVIEW_SOURCE | Out-Null")
        state["agents"][parent] = "junction"
    except (OSError, RuntimeError):
        shutil.copytree(SKILL, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        state["agents"][parent] = tree_id(target)


def managed_file(state, name, data):
    p = BIN / name
    if BIN.resolve() != BIN:
        raise RuntimeError(f"无效启动目录 {BIN}")
    if os.path.lexists(p) and (is_link(p) or not p.is_file() or sha(p) != state["files"].get(name)):
        raise RuntimeError(f"保留本地文件 {p}，请核对后重试")
    p.write_bytes(data)
    state["files"][name] = sha(p)
    save_json_atomic(STATE, state)


def stub(mode):
    return ('@echo off\r\nsetlocal\r\nset "PYTHONUTF8=1"\r\n'
            '"%~dp0..\\venv\\Scripts\\python.exe" -X utf8 -B "%~dp0launch.py" '
            + mode + ' %*\r\nexit /b %errorlevel%\r\n').encode("ascii")


def owned(state, name):
    p = HOME / name
    if name not in TOOLS or p.parent.resolve() != p.parent:
        raise RuntimeError(f"无效安装目录 {p}")
    if os.path.lexists(p) and (is_link(p) or name not in state["owned"]):
        raise RuntimeError(f"保留非本项目管理的目录 {p}")
    if name not in state["owned"]:
        state["owned"].append(name)
        save_json_atomic(STATE, state)
    return p


def bundle(state, name, package):
    dest = owned(state, "tools/" + name)
    url, expected = package
    with tempfile.TemporaryDirectory(dir=HOME) as work:
        archive = Path(work) / "download.zip"
        with urllib.request.urlopen(url, timeout=90) as stream, archive.open("wb") as output:
            shutil.copyfileobj(stream, output)
        if sha(archive) != expected:
            raise RuntimeError(f"{name} SHA-256 校验失败，已拒绝安装")
        with zipfile.ZipFile(archive) as z:
            z.extractall(work)
        folder, = [p for p in Path(work).iterdir() if p.is_dir()]
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            shutil.copytree(folder, dest, dirs_exist_ok=True)
        else:
            folder.rename(dest)
    return dest


def add_path(state, path):
    if path.is_dir():
        if str(path) not in state["paths"]:
            state["paths"].append(str(path))
        os.environ["PATH"] = str(path) + os.pathsep + os.environ["PATH"]


def prepare_python(state):
    owned(state, "venv")
    if not usable(PY, "-c", "import sys; assert sys.version_info >= (3,9)"):
        run(sys.executable, "-m", "venv", "--without-pip", HOME / "venv")
    if not PY.is_file():
        raise RuntimeError("无法创建 Python 虚拟环境")
    BIN.mkdir(exist_ok=True)
    managed_file(state, "launch.py", (ROOT / "scripts/windows_launcher.py").read_bytes())
    managed_file(state, "sjtu-review.cmd", stub("review"))


def python_packages(state):
    if not usable(PY, "-m", "pip", "--version"):
        run(PY, "-m", "ensurepip")
    def ensure(package, test):
        if not usable(PY, "-c", test):
            run(PY, "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", package)
            run(PY, "-c", test)

    ensure("Pillow", "from PIL import Image, ImageDraw, ImageStat")
    ffmpeg = shutil.which("ffmpeg.exe")
    if not ffmpeg or not usable(ffmpeg, "-version"):
        probe = "import imageio_ffmpeg as f; print(f.get_ffmpeg_exe())"
        ensure("imageio-ffmpeg", probe)
        ffmpeg = run(PY, "-c", probe, capture=True)
    run(ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=size=32x32",
        "-frames:v", "1", "-f", "null", "-", timeout=30)
    state["ffmpeg"] = ffmpeg


def poppler(state):
    def valid():
        for name in ("pdftotext", "pdftoppm", "pdfimages"):
            exe = shutil.which(name + ".exe")
            if not exe or "miktex" in exe.lower() or not usable(exe, "-v"):
                return False
        return True
    if state.get("poppler"):
        add_path(state, Path(state["poppler"]))
    if not valid():
        add_path(state, bundle(state, "poppler", POPPLER) / "Library/bin")
    if not valid():
        raise RuntimeError("Poppler 工具验证失败")
    # MiKTeX supplies a second pdftotext that loses Unicode paths on Windows.
    state["poppler"] = str(Path(shutil.which("pdftotext.exe")).parent)


def canvas(state):
    node_test = 'process.exit(Number(process.versions.node.split(".")[0]) < 20 ? 1 : 0)'
    if not usable("node.exe", "-e", node_test):
        add_path(state, bundle(state, "node", NODE))
    run("node.exe", "-e", node_test)
    from _common import find_sjtu_canvas_cmd
    existing = find_sjtu_canvas_cmd()
    if existing and usable(*existing, "--help"):
        if len(existing) == 2:
            state["canvas"] = existing[1]
    else:
        repo = owned(state, "tools/canvas")
        entry = repo / "dist/cli/index.js"
        if not usable("node.exe", entry, "--help"):
            if not (repo / ".git").exists():
                run("git.exe", "init", repo)
            run("git.exe", "fetch", "--depth=1", "https://github.com/Uniseem/sjtu-canvas-mcp.git",
                CANVAS_REV, cwd=repo)
            run("git.exe", "checkout", "--detach", CANVAS_REV, cwd=repo)
            if not shutil.which("npm.cmd"):
                add_path(state, bundle(state, "node", NODE))
            run("npm.cmd", "install", "--include=dev", "--ignore-scripts", "--no-audit",
                "--no-fund", "--no-package-lock", cwd=repo)
            run("npm.cmd", "run", "build", cwd=repo)
            run("node.exe", entry, "--help")
        state["canvas"] = str(entry)
    if state.get("canvas"):
        os.environ["SJTU_REVIEW_CANVAS_JS"] = state["canvas"]
        if not shutil.which("sjtu-canvas.cmd") or "sjtu-canvas.cmd" in state["files"]:
            managed_file(state, "sjtu-canvas.cmd", stub("canvas"))


def tex(state):
    if not shutil.which("xelatex.exe"):
        base = Path(os.environ["LOCALAPPDATA"]) / "Programs/MiKTeX/miktex/bin/x64"
        if not (base / "xelatex.exe").is_file():
            winget("MiKTeX.MiKTeX")
        add_path(state, base)
    version = run("xelatex.exe", "--version", capture=True)
    if "miktex" not in version.lower():
        return
    # Install fonts explicitly before XeTeX tries to create a missing font metric.
    from _platform import windows_fonts
    if not {"SimSun", "Microsoft YaHei"} <= windows_fonts() and not usable("kpsewhich.exe", "FandolSong-Regular.otf"):
        run("miktex.exe", "packages", "install", "fandol", timeout=240)
    # Only the installer may opt into on-the-fly package installation.
    os.environ["SJTU_REVIEW_TEX_SETUP"] = "1"


def remove_tree(path):
    def writable(fn, file, exc):
        if fn not in (os.remove, os.unlink, os.rmdir):
            raise exc[1]
        os.chmod(file, stat.S_IWRITE)
        fn(file)
    shutil.rmtree(path, onerror=writable)


def uninstall(state):
    for parent in AGENTS:
        mode = state["agents"].get(parent)
        target = USER / parent / "sjtu-course-review"
        if not mode or not os.path.lexists(target):
            continue
        if mode == "junction" and is_link(target) and target.resolve() == SKILL:
            target.rmdir()  # Never recurse through a junction.
        elif mode != "junction" and not is_link(target) and tree_id(target) == mode:
            remove_tree(target)
        else:
            print(f"保留已变更的 Skill {target}")
    if state.get("path_added"):
        set_path(False)
    for name in STUBS:
        path = BIN / name
        if (path.is_file() and not is_link(path) and path.parent.resolve() == BIN
                and sha(path) == state["files"].get(name)):
            path.unlink()
    for name in TOOLS:
        path = HOME / name
        if name not in state["owned"] or not path.is_dir():
            continue
        if is_link(path) or path.parent.resolve() != path.parent:
            raise RuntimeError(f"安装路径发生变化，停止清理 {path}")
        if name == "tools/canvas" and (path / ".git").exists():
            if (not usable("git.exe", "diff", "--quiet", "HEAD", cwd=path)
                    or run("git.exe", "status", "--porcelain", cwd=path, capture=True)
                    or run("git.exe", "rev-parse", "HEAD", cwd=path, capture=True) != CANVAS_REV):
                print(f"保留有改动的 Canvas 仓库 {path}")
                continue
        remove_tree(path)
    STATE.unlink()
    for d in (BIN, HOME / "tools", HOME):
        try:
            d.rmdir()
        except OSError:
            pass
    print("已卸载。保留源码仓库、课程、偏好、登录数据及独立安装的共享软件。")


def main():
    parser = argparse.ArgumentParser()
    for option in ("minimal", "nopdf", "nocanvas", "nopath", "allagents", "repair", "uninstall", "sync"):
        parser.add_argument("--" + option, action="store_true")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Windows only")
    os.environ.update(PYTHONUTF8="1", SJTU_REVIEW_NO_UPDATE_CHECK="1", GIT_TERMINAL_PROMPT="0")
    if STATE.is_file():
        state = json.loads(STATE.read_text(encoding="utf-8"))
        if Path(state["repo"]) != ROOT:
            parser.error(f"该位置已绑定其他仓库 {state['repo']}，请使用原仓库更新或卸载。")
    elif args.uninstall or args.sync:
        return 0
    else:
        state = dict(repo=str(ROOT), paths=[], files={}, agents={}, owned=[], path_added=False)
    if args.repair:
        for flag in state.get("options", []):
            if flag in ("nopdf", "nocanvas", "nopath", "allagents"):
                setattr(args, flag, True)
    if args.uninstall:
        uninstall(state)
        return 0
    if args.sync:
        for parent in AGENTS:
            if parent in state["agents"] and state["agents"][parent] != "junction":
                register(state, parent)
                save_json_atomic(STATE, state)
        managed_file(state, "launch.py", (ROOT / "scripts/windows_launcher.py").read_bytes())
        return 0
    HOME.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(BIN) and is_link(BIN):
        parser.error("安装 bin 目录不能是联接或符号链接")
    state["options"] = [f for f in ("nopdf", "nocanvas", "nopath", "allagents") if getattr(args, f)]
    state["python"] = sys._base_executable
    for path in state["paths"].copy():
        add_path(state, Path(path))
    if state.get("canvas"):
        os.environ["SJTU_REVIEW_CANVAS_JS"] = state["canvas"]
    print(f"安装位置 {HOME}，可用空间 {shutil.disk_usage(HOME).free / 2**30:.1f} GiB")
    print("仅注册 CLI 和 Skill" if args.minimal else
          "检查并补齐缺失组件。优先复用已有依赖，私有工具使用独立目录。")
    failed = []

    def step(label, fn, *params):
        start = time.monotonic()
        print(f"· {label}", flush=True)
        try:
            fn(*params)
            print(f"  已完成 ({time.monotonic() - start:.1f}s)", flush=True)
        except (OSError, RuntimeError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
            failed.append(label)
            print(f"[未完成] {label}  {exc}", file=sys.stderr)
        save_json_atomic(STATE, state)

    try:
        prepare_python(state)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.error(f"无法准备命令入口：{exc}")
    if not args.minimal:
        def ensure_git():
            if not usable("git.exe", "--version"):
                winget("Git.Git")
                add_path(state, Path(os.environ["LOCALAPPDATA"]) / "Programs/Git/cmd")
                run("git.exe", "--version")
        step("Git", ensure_git)
        step("Pillow / FFmpeg", python_packages, state)
        step("Poppler", poppler, state)
        if not args.nocanvas:
            step("Node.js / SJTU Canvas", canvas, state)
        if not args.nopdf:
            step("XeLaTeX / MiKTeX", tex, state)
    for parent in AGENTS:
        if parent == AGENTS[0] or args.allagents or (USER / parent.split("/")[0]).is_dir():
            step(f"注册 {parent}", register, state, parent)
    if not args.nopath:
        def add_bin():
            state["path_added"] = set_path(True) or state["path_added"]
        step("用户 PATH", add_bin)

    print(f"命令入口 {BIN / 'sjtu-review.cmd'}", flush=True)
    cmd = [PY, "-X", "utf8", "-B", BIN / "launch.py", "review", "preflight", "--offline"]
    if not args.minimal and not args.nopdf:
        cmd.append("--test-pdf")
    print("· 验证所选功能，首次编译可能需要下载 TeX 宏包", flush=True)
    if subprocess.call(cmd):
        failed.append("功能验证")
    # Verify compilation again without permission to install additional packages.
    if os.environ.pop("SJTU_REVIEW_TEX_SETUP", "") and "功能验证" not in failed:
        step("离线复验普通讲义与速查卡", run, *cmd)
    state["incomplete"] = failed
    save_json_atomic(STATE, state)
    if failed:
        print("部分功能未完成：" + "、".join(failed) + "。运行 sjtu-review preflight --repair 重试。")
        return 2
    print("已完成所选安装项目。新终端可使用命令，当前会话可直接调用上面的完整路径。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
