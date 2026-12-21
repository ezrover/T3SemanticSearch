#!/usr/bin/env bash
# SessionStart hook: ensure .claude/skills resolves to .agents/skills on Windows.
#
# .agents/skills holds the real skill files (Gemini Antigravity and Codex read it natively).
# .claude/skills is tracked as a git symlink to ../.agents/skills, which works on macOS and Linux.
# On Windows without symlinks enabled, git checks it out as a text placeholder (and rclone --links
# writes skills.rclonelink). This hook replaces the placeholder with an NTFS directory junction
# (no admin needed), marks it skip-worktree so git status stays clean, and asks Claude Code to
# reload skills. Fail-open (P1): always exits 0.

cd "${CLAUDE_PROJECT_DIR:-.}" 2>/dev/null || exit 0

link=".claude/skills"
target=".agents/skills"

[ -d "$link" ] && exit 0
[ -d "$target" ] || exit 0

case "$(uname -s)" in
  MINGW* | MSYS* | CYGWIN*) ;;
  *) exit 0 ;;
esac

rm -f ".claude/skills.rclonelink" 2>/dev/null || :
rm -f "$link" 2>/dev/null || :
if [ -e "$link" ] || [ -L "$link" ]; then
  rmdir "$link" 2>/dev/null || :
fi
if [ -e "$link" ] || [ -L "$link" ]; then
  exit 0
fi

if ! SKILLS_LINK="$(cygpath -w "$PWD/$link")" SKILLS_TARGET="$(cygpath -w "$PWD/$target")" \
  powershell.exe -NoProfile -NonInteractive -Command \
  'New-Item -ItemType Junction -Path $env:SKILLS_LINK -Target $env:SKILLS_TARGET | Out-Null' >/dev/null 2>&1; then
  git update-index --no-skip-worktree "$link" 2>/dev/null || :
  git checkout -- "$link" 2>/dev/null || :
  exit 0
fi

git update-index --skip-worktree "$link" 2>/dev/null || :
exclude="$(git rev-parse --git-path info/exclude 2>/dev/null)"
if [ -n "$exclude" ] && ! grep -qxF "/$link/" "$exclude" 2>/dev/null; then
  mkdir -p "$(dirname "$exclude")" && echo "/$link/" >>"$exclude"
fi

echo '{"hookSpecificOutput":{"hookEventName":"SessionStart","reloadSkills":true}}'
