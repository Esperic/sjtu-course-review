"""Update the checkout backing this CLI. Automatic checks never fetch or merge."""
from __future__ import annotations

import argparse
from _platform import dispatch, install_home, lock_check
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import time

PUBLIC = "https://github.com/Esperic/sjtu-course-review.git"
WEEK = 7 * 86400


def git(root, *args, timeout=5):
    # A caller (for example a Git hook) may be operating in a different repository.
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"):
        env.pop(key, None)
    return subprocess.run(
        ["git", *args], cwd=root, stdin=subprocess.DEVNULL, capture_output=True,
        encoding="utf-8", errors="replace", check=True, timeout=timeout,
        env=env,
    ).stdout.strip()


def stamp(root):
    home = install_home()
    key = hashlib.sha256(os.fsencode(root)).hexdigest()[:16]
    return home / "checks" / key


def check_remote(root):
    line = git(root, "-c", "credential.helper=", "ls-remote", "--exit-code",
               PUBLIC, "refs/heads/main", timeout=3)
    remote = line.partition("\t")[0]
    try:
        git(root, "merge-base", "--is-ancestor", remote, "HEAD")
    except subprocess.CalledProcessError:
        # The remote tip may be ahead of HEAD or absent from the local object database.
        print("[sjtu-review] GitHub main 有新提交，可运行 sjtu-review update 更新。", file=sys.stderr)


def weekly_check(root):
    """One nonblocking cache lock per installation, including parallel agent runs."""
    if not (root / ".git").exists():
        return
    try:
        path = stamp(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+") as cache:
            lock_check(cache)
            cache.seek(0)
            now = time.time()
            due = cache.read(32).strip()
            if due.isdecimal() and now < int(due) <= now + WEEK:
                return
            # Only the official main checkout opts into public GitHub lookups.
            origin = git(root, "config", "--get", "remote.origin.url")
            if origin.removesuffix(".git") not in (
                PUBLIC.removesuffix(".git"), "git@github.com:Esperic/sjtu-course-review",
                "ssh://git@github.com/Esperic/sjtu-course-review",
            ) or git(root, "branch", "--show-current") != "main":
                return
            try:
                check_remote(root)
                delay = WEEK
            except subprocess.SubprocessError:
                delay = 86400
            cache.truncate(0)
            cache.write(str(int(now + delay)))
    except (ImportError, OSError, UnicodeError, subprocess.SubprocessError):
        # Offline, read-only HOME, unavailable Git or another process checking.
        return


def main():
    parser = argparse.ArgumentParser(prog="sjtu-review update", description="更新当前安装的 sjtu-review，并离线检查依赖。")
    parser.parse_args()
    root = Path(__file__).resolve().parents[3]
    if not (root / ".git").exists() or not (root / "bin/sjtu-review").is_file():
        parser.error("当前安装缺少 Git 仓库。请按 README 克隆安装，或手动更新复制的 Skill。")
    print(f"安装目录 {root}", flush=True)
    try:
        if git(root, "branch", "--show-current") != "main":
            parser.error("仅支持更新 main。请先检查当前分支或分离的 HEAD。")
        if git(root, "status", "--porcelain", "--untracked-files=normal"):
            parser.error("安装目录有本地改动或未跟踪文件，请先保存并整理改动后再更新。")
        before = git(root, "rev-parse", "HEAD")
        git(root, "fetch", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main", timeout=90)
        target = git(root, "rev-parse", "refs/remotes/origin/main")
        if before != target:
            try:
                git(root, "merge-base", "--is-ancestor", before, target)
            except subprocess.CalledProcessError:
                parser.error("本地有独立提交，无法快进到 origin/main。请手动核对分支。")
            git(root, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", target,
                timeout=90)
            print(f"已更新 {before[:10]} → {target[:10]}", flush=True)
        else:
            print(f"已是最新版本 {before[:10]}", flush=True)
    except subprocess.TimeoutExpired:
        parser.error("Git 操作超时，请检查网络与安装目录的 git status。")
    except subprocess.CalledProcessError as exc:
        parser.error(f"Git 操作失败，请检查 origin、网络和工作区。{exc.stderr.strip()}")
    except OSError as exc:
        parser.error(f"无法运行 Git。{exc}")
    try:
        path = stamp(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(int(time.time() + WEEK)))
    except OSError:
        pass

    if os.name == "nt" and (install_home() / "install-state.json").is_file():
        sync = root / "scripts/windows_setup.py"
        if sync.is_file() and subprocess.call([sys.executable, "-B", str(sync), "--sync"]):
            parser.error("仓库已更新，但副本未同步。请检查本地修改后运行 sjtu-review preflight --repair。")
    # Launch the updated preflight in the same interpreter (including installer venv).
    print("正在检查依赖。如有缺失，可在安装目录运行 sjtu-review preflight --repair。", flush=True)
    dispatch(root / "bin/sjtu-review", ["preflight", "--offline"])


if __name__ == "__main__":
    main()
