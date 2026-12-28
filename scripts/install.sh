#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# sjtu-course-review One-Line Installer (Linux & macOS)
# Works across Antigravity, Codex CLI, Claude Code, Cursor, and generic agents.
# ==============================================================================

DEFAULT_REPO_URL="https://github.com/Esperic/sjtu-course-review.git"
REPO_URL="${SJTU_COURSE_REVIEW_REPO:-$DEFAULT_REPO_URL}"
INSTALL_HOME="${SJTU_COURSE_REVIEW_HOME:-$HOME/.sjtu-course-review}"
INSTALL_DIR="$INSTALL_HOME/repo"
BIN_DIR="$HOME/.local/bin"

USE_LOCAL=0
WITH_PYTHON_DEPS=1
WITH_CANVAS=1
WITH_PDF=1
WITH_POPPLER=1
ALLOW_SUDO=1
ALL_AGENTS=0
LOCAL_SRC=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo)
      REPO_URL="$2"
      shift
      ;;
    --local)
      USE_LOCAL=1
      ;;
    --minimal)
      WITH_PYTHON_DEPS=0
      WITH_CANVAS=0
      WITH_PDF=0
      WITH_POPPLER=0
      ;;
    --no-pdf)
      WITH_PDF=0
      ;;
    --no-canvas)
      WITH_CANVAS=0
      ;;
    --no-sudo)
      ALLOW_SUDO=0
      ;;
    --with-python-deps)
      WITH_PYTHON_DEPS=1
      ;;
    --with-canvas)
      WITH_CANVAS=1
      ;;
    --all-agents)
      ALL_AGENTS=1
      ;;
    -h|--help)
      cat <<'USAGE'
Usage: install.sh [OPTIONS]

Options:
  --repo <url>        Override Git repository URL
  --local             Install from the current local checkout instead of cloning
  --minimal           Register only, without automatic dependency installation
  --no-pdf            Skip TeX installation and PDF compilation test
  --no-canvas         Skip sjtu-canvas installation
  --no-sudo           Skip privileged system package installs
  --with-python-deps  Install missing Python packages in a private venv (default)
  --with-canvas       Install sjtu-canvas if missing (default)
  --all-agents        Register skill in Antigravity, Codex, Claude Code & Cursor
  -h, --help          Show this help
USAGE
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
  shift
done

# Auto-detect if invoked from inside a local git checkout (and not piped via stdin)
SCRIPT_PATH="${BASH_SOURCE[0]:-}"
if [[ -n "$SCRIPT_PATH" && -f "$SCRIPT_PATH" ]]; then
  CANDIDATE_ROOT="$(cd "$(dirname "$SCRIPT_PATH")/.." && pwd)"
  if [[ -f "$CANDIDATE_ROOT/skills/sjtu-course-review/SKILL.md" ]]; then
    LOCAL_SRC="$CANDIDATE_ROOT"
  fi
fi

OS="$(uname -s)"
APT_UPDATED=0
if [[ "$OS" == Darwin ]]; then
  export PATH="$PATH:/Library/TeX/texbin:/opt/homebrew/bin:/usr/local/bin"
fi

as_admin() {
  if [[ "$ALLOW_SUDO" == 0 ]]; then
    echo "[WARN] --no-sudo: skipping $*" >&2
    return 1
  elif [[ "$EUID" == 0 ]]; then
    "$@"
  elif ! command -v sudo >/dev/null 2>&1; then
    echo "[WARN] Administrator privileges unavailable. Skipping $*" >&2
    return 1
  elif [[ -t 0 ]]; then
    sudo "$@"
  else
    sudo -n "$@"
  fi
}

install_packages() {
  echo "==> Missing system dependencies: $*"
  if [[ "$OS" == Linux ]] && command -v apt-get >/dev/null 2>&1; then
    if [[ "$APT_UPDATED" == 0 ]]; then
      as_admin apt-get update || return 1
      APT_UPDATED=1
    fi
    as_admin apt-get install -y --no-upgrade --no-install-recommends "$@"
  elif [[ "$OS" == Darwin ]] && command -v brew >/dev/null 2>&1; then
    brew install "$@"
  else
    echo "[WARN] No supported package manager. Install $* manually." >&2
    return 1
  fi
}

install_tex() {
  case "$OS" in
    Linux)
      install_packages texlive-xetex texlive-lang-chinese texlive-latex-recommended \
        texlive-latex-extra texlive-pictures texlive-fonts-recommended fonts-noto-cjk fontconfig
      ;;
    Darwin)
      # BasicTeX conflicts with the full MacTeX cask. Repair it in place.
      if command -v tlmgr >/dev/null 2>&1; then
        as_admin "$(command -v tlmgr)" install collection-xetex collection-langchinese \
          collection-latexrecommended collection-latexextra collection-pictures \
          collection-fontsrecommended fandol
      elif [[ "$ALLOW_SUDO" == 1 ]]; then
        install_packages --cask mactex-no-gui
      else
        return 1
      fi
      ;;
    *) return 1 ;;
  esac
}

if [[ "$USE_LOCAL" == 1 && -z "$LOCAL_SRC" ]]; then
  echo "ERROR: --local requires a checkout containing scripts/install.sh" >&2
  exit 1
fi
if ! command -v python3 >/dev/null 2>&1 && [[ "$WITH_PYTHON_DEPS" == 1 ]]; then
  if [[ "$OS" == Darwin ]]; then install_packages python; else install_packages python3; fi
fi
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
  echo "ERROR: Python 3.9+ is required to run sjtu-review." >&2
  exit 1
fi

if [[ -n "$LOCAL_SRC" && ( "$USE_LOCAL" -eq 1 || "$REPO_URL" == "$DEFAULT_REPO_URL" ) ]]; then
  echo "==> Installing sjtu-course-review from local checkout: $LOCAL_SRC"
  INSTALL_DIR="$LOCAL_SRC"
else
  if ! command -v git >/dev/null 2>&1; then
    if [[ "$WITH_PYTHON_DEPS" == 0 ]]; then echo "ERROR: Git required to clone the repo." >&2; exit 1; fi
    install_packages git
  fi
  echo "==> Installing sjtu-course-review into $INSTALL_DIR"
  mkdir -p "$INSTALL_HOME"
  if [[ -d "$INSTALL_DIR/.git" ]]; then
    git -C "$INSTALL_DIR" pull --ff-only
  else
    git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
  fi
fi

SKILL_SRC="$INSTALL_DIR/skills/sjtu-course-review"
if [[ ! -f "$SKILL_SRC/SKILL.md" ]]; then
  echo "ERROR: Skill directory missing at $SKILL_SRC" >&2
  exit 1
fi

chmod +x "$INSTALL_DIR/bin/sjtu-review"

# 1. Link unified CLI dispatcher to ~/.local/bin/sjtu-review
mkdir -p "$BIN_DIR"
ln -sfn "$INSTALL_DIR/bin/sjtu-review" "$BIN_DIR/sjtu-review"
echo "  [CLI]   $BIN_DIR/sjtu-review -> $INSTALL_DIR/bin/sjtu-review"

# 2. Register Skill across detected Agent ecosystems
link_skill() {
  local parent_dir="$1"
  local label="$2"
  mkdir -p "$parent_dir"
  local dst="$parent_dir/sjtu-course-review"
  if [[ -d "$dst" && ! -L "$dst" ]]; then
    local backup="${dst}.bak.$(date +%Y%m%d%H%M%S)"
    echo "  [INFO]  Backing up existing non-symlink directory $dst -> $backup"
    mv "$dst" "$backup"
  fi
  ln -sfn "$SKILL_SRC" "$dst"
  echo "  [Skill] ($label) $dst -> $SKILL_SRC"
}

# Always install universal ~/.agents/skills (Codex CLI & open standard)
link_skill "$HOME/.agents/skills" "Universal / Codex"

# Antigravity
if [[ "$ALL_AGENTS" -eq 1 || -d "$HOME/.gemini" ]]; then
  link_skill "$HOME/.gemini/config/skills" "Antigravity"
fi

# Claude Code
if [[ "$ALL_AGENTS" -eq 1 || -d "$HOME/.claude" ]] || command -v claude >/dev/null 2>&1; then
  link_skill "$HOME/.claude/skills" "Claude Code"
fi

# Cursor
if [[ "$ALL_AGENTS" -eq 1 || -d "$HOME/.cursor" ]]; then
  link_skill "$HOME/.cursor/skills" "Cursor"
fi

# 3. Keep pip out of system-managed Python environments.
VENV="$INSTALL_HOME/venv"
python_deps() {
  local py="$1"
  "$py" -c 'from PIL import Image, ImageDraw, ImageStat' 2>/dev/null || echo pillow
  if ! command -v ffmpeg >/dev/null 2>&1; then
    "$py" -c 'import imageio_ffmpeg; imageio_ffmpeg.get_ffmpeg_exe()' 2>/dev/null || echo imageio-ffmpeg
  fi
}

setup_python() {
  local py="$VENV/bin/python"
  local pkg
  local missing=()
  if [[ ! -x "$py" ]] || ! "$py" -m pip --version >/dev/null 2>&1; then
    if ! python3 -m venv --system-site-packages "$VENV"; then
      [[ "$OS" == Linux ]] || return 1
      install_packages python3-venv || return 1
      python3 -m venv --system-site-packages "$VENV" || return 1
    fi
  fi
  while IFS= read -r pkg; do missing+=("$pkg"); done < <(python_deps "$py")
  if [[ ${#missing[@]} -gt 0 ]]; then
    "$py" -m pip install --disable-pip-version-check "${missing[@]}" || return 1
  fi
  # Explicit interpreter also works when the user's interactive PATH later changes.
  printf '#!/bin/bash\nexec %q -B %q "$@"\n' "$py" "$INSTALL_DIR/bin/sjtu-review" > "$INSTALL_HOME/launcher" || return 1
  chmod +x "$INSTALL_HOME/launcher" || return 1
  ln -sfn "$INSTALL_HOME/launcher" "$BIN_DIR/sjtu-review"
}

if [[ "$WITH_PYTHON_DEPS" == 1 && -n "$(python_deps python3)" ]]; then
  setup_python || echo "[WARN] Python dependency setup incomplete. Text-only workflows remain available." >&2
fi

# 4. Downloads, slide input and document output can fail independently.
if [[ "$WITH_CANVAS" == 1 ]] && ! command -v sjtu-canvas >/dev/null 2>&1 && [[ ! -x "$BIN_DIR/sjtu-canvas" ]]; then
  echo "==> Installing sjtu-canvas..."
  for tool in git curl; do
    if ! command -v "$tool" >/dev/null 2>&1; then
      install_packages "$tool" || echo "[WARN] Could not install $tool." >&2
    fi
  done
  if ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) < 20)' 2>/dev/null ||
      { ! command -v npm >/dev/null && ! command -v pnpm >/dev/null; }; then
    if [[ "$OS" == Darwin ]]; then
      install_packages node || echo "[WARN] Node installation failed." >&2
    else
      install_packages nodejs npm || echo "[WARN] Node installation failed." >&2
    fi
  fi
  if ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) < 20)' 2>/dev/null; then
    echo "[WARN] sjtu-canvas needs Node.js 20+. Upgrade Node and rerun this installer." >&2
  elif ! (installer="$(curl -fsSL https://raw.githubusercontent.com/Uniseem/sjtu-canvas-mcp/main/scripts/install.sh)" &&
          [[ -n "$installer" ]] && bash -c "$installer"); then
    echo "[WARN] Canvas sync unavailable. Existing local materials can still be used." >&2
  fi
fi

if [[ "$WITH_POPPLER" == 1 ]] && { ! command -v pdftotext >/dev/null || ! command -v pdftoppm >/dev/null || ! command -v pdfimages >/dev/null; }; then
  poppler=poppler-utils
  if [[ "$OS" == Darwin ]]; then poppler=poppler; fi
  install_packages "$poppler" || echo "[WARN] PDF input and previews may be unavailable." >&2
fi

if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
  echo '[Tip] Add to your shell profile: export PATH="$HOME/.local/bin:$PATH"'
fi

review="$BIN_DIR/sjtu-review"
if [[ "$WITH_PDF" == 1 ]]; then
  echo "==> Checking LaTeX packages and compiling a sample handout..."
  check_pdf() {
    local rc=0
    "$review" preflight --offline --test-pdf || rc=$?
    # Only the explicit PDF test failure may trigger a system package install.
    if [[ "$rc" != 0 && "$rc" != 2 ]]; then
      echo "[ERROR] Preflight failed (exit $rc). Skipping system repair." >&2
      exit "$rc"
    fi
    return "$rc"
  }
  if ! check_pdf; then
    echo "==> Attempting PDF dependency repair..."
    if ! install_tex || ! check_pdf; then
      echo "[WARN] PDF setup incomplete. Keep Markdown and retry in an interactive terminal later." >&2
    fi
  fi
else
  "$review" preflight --offline
fi
echo "==> Skill and CLI registered. See the checks above for available features."
