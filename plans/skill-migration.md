# Plan: Migrate Otaki Skills to Octave

## Background

Migrate 7 skills from the Otaki repo to Octave, adapting them for Octave's project context.

**Source skills (from Otaki):**

| Skill | Source Path | Target |
|-------|-------------|--------|
| create-work-item | `.roo/skills/create-work-item/SKILL.md` | `.agents/skills/create-work-item/SKILL.md` |
| plan-work-item | `.roo/skills/plan-work-item/SKILL.md` | `.agents/skills/plan-work-item/SKILL.md` |
| start-work-item | `.roo/skills/start-work-item/SKILL.md` | `.agents/skills/start-work-item/SKILL.md` |
| finish-work-item | `.roo/skills/finish-work-item/SKILL.md` | `.agents/skills/finish-work-item/SKILL.md` |
| create-release | `.roo/skills/create-release/SKILL.md` + `.agents/skills/merge-hotfix/SKILL.md` | `.agents/skills/create-release/SKILL.md` |
| discover-ready-issues | `.agents/skills/discover-ready-issues/SKILL.md` | `.agents/skills/discover-ready-issues/SKILL.md` |

## Key Adaptations Needed

Each skill references Otaki-specific elements that need to be generalized or adapted:

1. **Repository reference** - `Svagtlys/Otaki` → needs Octave repo (or parameterized)
2. **Test commands** - `backend/.venv/bin/pytest` → Octave's test runner
3. **Lint commands** - `backend/.venv/bin/ruff check .` → Octave's linter
4. **Build commands** - `cd frontend && npm run build` → Octave's build process
5. **DB migration commands** - `alembic upgrade head` → Octave's DB tooling (if any)
6. **Project tracker** - `gh project item-add 6` → Octave's project (if any)
7. **Docker publish workflow** - `.github/workflows/publish.yml` → Octave's CI/CD
8. **Existing Octave skills** - Octave already has `brainstorming`, `writing-plans`, `executing-plans`, `subagent-driven-development` - these skills reference them

## Questions to Clarify

1. **What is the GitHub repo for Octave?** (owner/repo for `gh` commands)
2. **What is Octave's tech stack?** (test runner, linter, build tool)
3. **Does Octave use a branching model?** (GitFlow, trunk-based, etc.)
4. **Does Octave have Docker publishing / CI workflows?**
5. **Should skills use placeholder values (to be filled later) or be made generic/parameterized?**

## Current Octave Skills (already present)

- brainstorming
- writing-plans
- executing-plans
- subagent-driven-development
- test-driven-development
- verification-before-completion
- dispatching-parallel-agents
- receiving-code-review
- requesting-code-review
- using-superpowers
- using-git-worktrees
- systematic-debugging
- add-mcp-integration
- rebuild-context-vault
- writing-skills

## Plan

### Phase 1: Information Gathering

- [ ] Determine Octave's GitHub repo (owner/repo)
- [ ] Determine Octave's tech stack (test/lint/build commands)
- [ ] Determine Octave's branching conventions
- [ ] Check for existing CI/CD workflows

### Phase 2: Create Skills

For each skill, the adaptation process is:

1. Read the source skill from Otaki
2. Replace Otaki-specific references with Octave equivalents
3. Adapt commands, paths, and conventions
4. Ensure cross-references between skills work (e.g., `plan-work-item` references `start-work-item`)
5. Write the adapted skill to `.agents/skills/<name>/SKILL.md`

- [ ] Create `.agents/skills/create-work-item/SKILL.md`
- [ ] Create `.agents/skills/plan-work-item/SKILL.md`
- [ ] Create `.agents/skills/start-work-item/SKILL.md`
- [ ] Create `.agents/skills/finish-work-item/SKILL.md`
- [ ] Create `.agents/skills/create-release/SKILL.md` (merged with merge-hotfix)
- [ ] Create `.agents/skills/discover-ready-issues/SKILL.md`

### Phase 3: Verification

- [ ] Verify cross-references between skills are consistent
- [ ] Verify all skill frontmatter is correct
- [ ] Check that skills align with existing Octave skill conventions

## Cross-Reference Map

Skills reference each other:

| Skill | References |
|-------|-----------|
| `create-work-item` | None (standalone) |
| `plan-work-item` | `start-work-item`, `brainstorming`, `writing-plans`, `executing-plans` |
| `start-work-item` | `plan-work-item`, `brainstorming`, `writing-plans` |
| `finish-work-item` | `start-work-item`, `plan-work-item`, `subagent-driven-development`, `executing-plans` |
| `create-release` | `create-work-item`, `merge-hotfix` (merged in) |
| `discover-ready-issues` | None (standalone) |
