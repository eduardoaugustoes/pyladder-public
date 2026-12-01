#!/usr/bin/env bash
# Ship local changes in one command: branch -> commit -> push -> PR -> merge ->
# pull main -> install the app -> check the learner's Python progress survived.
#
# Why a separate script and not part of app/install.sh: installing is something
# you do just to try a build, and it must stay free of side effects outside this
# Mac. Shipping publishes code, so it is an explicit, separate act.
#
# There is no "approve" step on purpose: GitHub refuses an approval from the PR's
# own author, and this repo has no branch protection that requires one.
#
#   Usage:  scripts/ship.sh "feat(x): what changed"            # full ship
#           scripts/ship.sh --no-merge "fix(y): ..."           # stop after opening the PR
#           scripts/ship.sh --no-install "docs: ..."           # merge, skip app/install.sh
#           scripts/ship.sh --body "longer text" "feat: ..."   # PR body
#           scripts/ship.sh --dry-run "feat: ..."              # print, change nothing
set -euo pipefail

MERGE=1 INSTALL=1 DRY=0 BODY="" MESSAGE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --no-merge)   MERGE=0; INSTALL=0 ;;
    --no-install) INSTALL=0 ;;
    --dry-run)    DRY=1 ;;
    --body)       shift; BODY="${1:?--body needs text}" ;;
    -h|--help)    sed -n '2,17p' "$0"; exit 0 ;;
    -*)           echo "unknown option: $1" >&2; exit 2 ;;
    *)            [ -z "$MESSAGE" ] || { echo "only one message, quoted" >&2; exit 2; }
                  MESSAGE="$1" ;;
  esac
  shift
done
[ -n "$MESSAGE" ] || { echo "usage: scripts/ship.sh [--no-merge] [--no-install] [--body TEXT] [--dry-run] \"type(scope): message\"" >&2; exit 2; }

cd "$(git rev-parse --show-toplevel)"
LIVE_DB="sidecar/pyladder-exercises.sqlite3"

run() { if [ "$DRY" = 1 ]; then echo "+ $*"; else "$@"; fi; }
die() { echo "ship: $*" >&2; exit 1; }

# Refuse states where an automatic commit would capture the wrong thing.
GITDIR="$(git rev-parse --git-dir)"
for marker in MERGE_HEAD REBASE_HEAD rebase-merge rebase-apply CHERRY_PICK_HEAD; do
  [ -e "$GITDIR/$marker" ] && die "a merge, rebase or cherry-pick is in progress; finish it first"
done
command -v gh >/dev/null || die "gh (GitHub CLI) is required"

progress_count() {
  [ -f "$LIVE_DB" ] && sqlite3 -readonly "$LIVE_DB" "select count(*) from memory_state" 2>/dev/null || echo "n/a"
}
BEFORE="$(progress_count)"

BRANCH="$(git rev-parse --abbrev-ref HEAD)"
CREATED=""
# On a refusal, put the user back where they started; their files stay untouched.
undo_branch() {
  [ -n "$CREATED" ] && [ "$DRY" = 0 ] || return 0
  git checkout -q main && git branch -q -D "$CREATED"
}
if [ "$BRANCH" = "main" ]; then
  # A branch name from the message: "feat(app): Add X" -> ship/feat-app-add-x
  SLUG="$(printf '%s' "$MESSAGE" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/-/g; s/^-+|-+$//g' | cut -c1-50)"
  BRANCH="ship/${SLUG:-change}"
  git show-ref --quiet "refs/heads/$BRANCH" && die "branch $BRANCH already exists; ship from it or reword the message"
  run git checkout -b "$BRANCH"
  CREATED="$BRANCH"
fi

# Stage everything .gitignore allows, but never a file that looks like a secret.
run git add -A
SECRETS="$(git diff --cached --name-only | grep -Ei '(^|/)(\.env(\..*)?|credentials\.json|settings\.local\.json|id_rsa.*|.*\.pem|.*\.p12|.*\.key)$' || true)"
if [ -n "$SECRETS" ]; then
  run git reset -q
  undo_branch
  die "refusing to commit files that look like secrets:
$SECRETS"
fi

# In a dry run nothing was staged, so ask the working tree instead of the index.
if { [ "$DRY" = 1 ] && [ -z "$(git status --porcelain)" ]; } || { [ "$DRY" = 0 ] && git diff --cached --quiet; }; then
  [ -n "$(git log --oneline "origin/main..HEAD" 2>/dev/null)" ] || { undo_branch; die "nothing to ship: no changes and no unpushed commits"; }
  echo "ship: no new changes; shipping the commits already on $BRANCH"
else
  [ "$DRY" = 1 ] && git status --short || git diff --cached --stat | tail -1
  run git commit -q -m "$MESSAGE"
fi

run git push -q -u origin "$BRANCH"

PR="$(gh pr view "$BRANCH" --json url --jq .url 2>/dev/null || true)"
if [ -z "$PR" ]; then
  run gh pr create --base main --head "$BRANCH" --title "$MESSAGE" --body "${BODY:-$MESSAGE}"
  [ "$DRY" = 1 ] || PR="$(gh pr view "$BRANCH" --json url --jq .url)"
fi
echo "ship: PR ${PR:-<dry-run>}"

[ "$MERGE" = 1 ] || { echo "ship: stopped after opening the PR (--no-merge)"; exit 0; }

run gh pr merge "$BRANCH" --merge --delete-branch
run git checkout -q main
run git pull -q --ff-only
git show-ref --quiet "refs/heads/$BRANCH" && run git branch -q -D "$BRANCH"
echo "ship: merged; main is at $(git log -1 --format='%h %s')"

if [ "$INSTALL" = 1 ]; then
  run ./app/install.sh
fi

AFTER="$(progress_count)"
if [ "$BEFORE" != "$AFTER" ]; then
  die "Python progress changed: memory_state was $BEFORE, now $AFTER. Check $LIVE_DB before doing anything else."
fi
echo "ship: done. Python progress intact (memory_state $AFTER)."
