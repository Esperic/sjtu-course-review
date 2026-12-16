#!/usr/bin/env bash
set -euo pipefail

# Clean uninstaller for sjtu-course-review (never deletes your course review notes!)

INSTALL_HOME="${SJTU_COURSE_REVIEW_HOME:-$HOME/.sjtu-course-review}"
BIN_LINK="$HOME/.local/bin/sjtu-review"

echo "==> Removing sjtu-course-review symlinks..."
for target in \
  "$BIN_LINK" \
  "$HOME/.agents/skills/sjtu-course-review" \
  "$HOME/.gemini/config/skills/sjtu-course-review" \
  "$HOME/.claude/skills/sjtu-course-review" \
  "$HOME/.cursor/skills/sjtu-course-review"; do
  if [[ -L "$target" ]]; then
    rm -f "$target"
    echo "  Removed symlink: $target"
  fi
done

if [[ -d "$INSTALL_HOME/repo" ]]; then
  rm -rf "$INSTALL_HOME/repo"
  echo "  Removed cloned repo: $INSTALL_HOME/repo"
fi

echo "✅ Uninstalled sjtu-course-review. (Your personal preferences and course review folders were NOT touched.)"
