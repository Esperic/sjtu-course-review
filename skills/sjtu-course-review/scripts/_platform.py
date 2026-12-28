"""Small OS boundary shared by the CLI and its subprocesses."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.request import url2pathname


def install_home() -> Path:
    return Path(os.environ.get("SJTU_COURSE_REVIEW_HOME") or "~/.sjtu-course-review").expanduser()


def lock_check(handle) -> None:
    """Nonblocking lock. The caller closes the handle to release it."""
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def dispatch(script: Path, args: list[str]) -> None:
    cmd = [sys.executable, "-B", str(script), *args]
    if os.name == "nt":
        # The CRT exec emulation can return control before the child completes.
        raise SystemExit(subprocess.call(cmd))
    os.execv(sys.executable, cmd)


def safe_name(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).rstrip(". ") or "_"
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", name.split(".")[0], re.I):
        return "_" + name
    return name


def local_file(uri: str) -> Path:
    value = uri.removeprefix("file://")
    if value.startswith("//"):
        return Path(url2pathname(value))
    return Path(url2pathname(value if value.startswith("/") else "//" + value))


def windows_fonts() -> set[str]:
    if os.name != "nt":
        return set()
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    return {family for file, family in (("simsun.ttc", "SimSun"), ("msyh.ttc", "Microsoft YaHei"))
            if (fonts / file).is_file()}
