#!/usr/bin/env bash
# ship — the merge gate for Octave Pi (see docs/WORKFLOW.md).
#
#   scripts/ship.sh          run the full gate, print verdict
#   scripts/ship.sh --go     gate again; if green, merge into develop + push
#
# Gate = backend pytest + frontend vitest + tsc/vite build.
# Non-green at any step = no ship. No PRs involved.
set -euo pipefail

ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"

MODE="${1:-gate}"
FAILURES=()

step() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
ok()   { printf '   \033[32mok:\033[0m %s\n' "$*"; }
bad()  { printf '   \033[31mFAIL:\033[0m %s\n' "$*"; }

BRANCH="$(git branch --show-current)"
DIRTY="$(git status --porcelain)"

if [[ "$BRANCH" == "develop" || "$BRANCH" == "main" ]]; then
  echo "Refusing: you are on $BRANCH. Check out a feature/* or chore/* branch first." >&2
  exit 1
fi
if [[ -n "$DIRTY" ]]; then
  bad "working tree is dirty — commit or stash first:"
  echo "$DIRTY" | sed 's/^/     /'
  exit 1
fi

step "backend: uv run pytest tests/ (quiet)"
if (cd backend && uv run pytest tests/ -q --maxfail=20); then
  ok "backend tests green"
else
  FAILURES+=("backend tests")
fi

step "frontend: vitest run"
if (cd frontend && npm run test --silent); then
  ok "frontend unit tests green"
else
  FAILURES+=("frontend tests")
fi

step "frontend: tsc -b && vite build"
if (cd frontend && npm run build --silent); then
  ok "typecheck + build green"
else
  FAILURES+=("frontend build")
fi

echo
if [[ ${#FAILURES[@]} -gt 0 ]]; then
  bad "GATE FAILED: ${FAILURES[*]}"
  exit 1
fi
ok "GATE GREEN — $BRANCH is shippable"

if [[ "$MODE" != "--go" ]]; then
  echo
  echo "Next: fresh-context review session (read the diff + the checklist item),"
  echo "fix findings, re-run this gate, then:  scripts/ship.sh --go"
  exit 0
fi

step "merging $BRANCH -> develop (--no-ff)"
git checkout develop
git pull --ff-only origin develop
git merge --no-ff "$BRANCH" -m "Merge branch '$BRANCH' into develop"
ok "merged"

step "pushing develop"
git push origin develop
ok "pushed"

echo
echo "Shipped. Cleanup: git branch -d $BRANCH (and remove its worktree if any)."
