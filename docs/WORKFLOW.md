# Ship workflow (implement → test → review → fix → develop)

Supersedes GitHub PRs as the merge gate and GitHub issues as the backlog,
2027-01-08. GitHub stays a **remote** (backup, Dependabot, cloud CI safety
net) — not a workflow. The backlog lives in-repo: `docs/TODO.md`,
`docs/uiux-to-do.md`, README Roadmap. In-repo checklists beat issues for an
agent-driven loop: they sit next to the code, are versioned, and the
checkbox flip lands atomically with the work that closes it.

## The five steps

1. **Implement** — worktree off `develop` on a `feature/*` or `chore/*`
   branch (git branches stay; they keep the merge reversible and diffs
   reviewable). One checklist item per branch where possible.
2. **Test** — one-command gate, non-green = no ship:

   ```bash
   scripts/ship.sh          # runs the full gate, prints verdict
   ```

   Gate = backend `uv run pytest` + frontend `vitest run` + `tsc -b &&
   vite build` (+ container E2E when auth/sessions/storage are touched).
3. **Review** — a *separate* session with fresh context (no anchoring to
   the implementer's reasoning). It reads only the diff plus the checklist
   item and checks: correctness against the item, scope creep, test
   sufficiency, security/permission surface (auth, owner-gating, secrets),
   doc sync. Review output is written into the branch (e.g.
   `docs/reviews/<branch>.md`) so the fix step has an artifact.
4. **Fix** — same branch, address findings, re-run the gate.
5. **Ship** — merge to `develop`, push, remove worktree:

   ```bash
   scripts/ship.sh --go     # gate again, then merge --no-ff + push
   ```

   Commit message references the checklist item (e.g.
   "uiux §1.1 page soft-delete + undo"); flip the checkbox in the same or
   a follow-up commit.

## What replaces what

| Old (GitHub) | New (in-repo) |
|---|---|
| PR as merge gate | `scripts/ship.sh` gate + fresh-context review session |
| CI on `pull_request` | local gate (fast, primary) **plus** Actions on `push` to `develop` (cloud safety net: different node/python envs) |
| Issues as backlog | `docs/TODO.md`, `docs/uiux-to-do.md`, README Roadmap |
| Issue automation (`auto-unblock`, `project-automation`) | retired — see drain note below |
| Dependabot PRs | keep: CI still runs on them; merge when green |

## Human spot-check (the only required human step)

Review-by-agent catches mechanical issues (missing tests, scope creep,
inconsistency) but shares model blind spots. Momo eyeballs exactly:
auth/permission changes, destructive operations, secrets handling, money,
and "does it feel right" on UX. Everything else ships on green gate +
clean review.

## Conventions

- `develop` is the default branch and the only integration point; no
  long-lived parallel branches.
- No push to `develop` that skips the gate (local enforcement + cloud CI
  as backstop; a pre-push hook can hard-enforce later if needed).
- Checklist item closed ⇒ checkbox flipped ⇒ commit message cites it.
  That triple is the audit trail; no PR needed for traceability.

## Open drain (one-time, then the issue system retires)

- ~25 open legacy issues (#50–#59 view items, #119 mobile shell, #158,
  #195, …) → already mirrored into `docs/uiux-to-do.md` §10; close them
  with a pointer comment once triaged.
- Delete `.github/workflows/auto-unblock.yml` + `project-automation.yml`
  once no issues remain in the ready-for-agent loop.
