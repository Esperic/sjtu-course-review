"""Installed next to the two ASCII cmd stubs. Keep user paths out of batch syntax."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

home = Path(__file__).resolve().parents[1]
state = json.loads((home / "install-state.json").read_text(encoding="utf-8"))
os.environ["SJTU_COURSE_REVIEW_HOME"] = str(home)
paths = list(reversed(state["paths"]))
if state.get("poppler"):
    paths.insert(0, state["poppler"])
os.environ["PATH"] = os.pathsep.join([*dict.fromkeys(paths), os.environ.get("PATH", "")])
if state.get("ffmpeg"):
    os.environ["SJTU_REVIEW_FFMPEG"] = state["ffmpeg"]
if state.get("canvas"):
    os.environ["SJTU_REVIEW_CANVAS_JS"] = state["canvas"]
if sys.argv.pop(1) == "canvas":
    raise SystemExit(subprocess.call(["node.exe", state["canvas"], *sys.argv[1:]]))
runpy.run_path(str(Path(state["repo"]) / "bin/sjtu-review"), run_name="__main__")
