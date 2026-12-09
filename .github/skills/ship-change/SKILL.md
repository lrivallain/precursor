---
name: ship-change
description: Take an accepted Precursor issue (or a focused local change) to an open, green pull request - claim the issue, branch, run the quality gates, add docs and a changelog fragment, commit, open the PR, and fix CI. Use when asked to implement, fix, ship or open a PR for something in this repository.
---

# Ship a change

Drive one focused change from an issue to an open, green PR, following
`AGENTS.md`, `ARCHITECTURE.md` and `.github/copilot-instructions.md`. You open
the PR; you never merge it.

## 1. Claim the issue

Skip this step for a change without an issue.

- `gh issue view <n> --json labels,assignees` must show `status:accepted` or
  `status:spec-approved`. Anything else (`needs-triage`, `status:spec-draft`,
  `status:needs-info`, no status) means the maintainer has not cleared it:
  stop and say so.
- If it is assigned to someone else, or labelled `runner:local` /
  `runner:hosted`, another agent or person has it: stop.
- Claim it: `gh issue edit <n> --add-assignee @me --add-label runner:local`.
  The Issue status workflow then moves it to `status:in-progress`.
- If the issue has an approved spec (a comment starting `### Spec`), it is
  your acceptance criteria.

## 2. Make the change

1. **Scope.** Summarise what will change. If it mixes unrelated concerns,
   stop and propose a split. Without an approved spec, list the hazard
   families that apply yourself (**Hazards** in
   `.github/skills/review/SKILL.md`) before writing code.
2. **Branch** off `main`: `feat/<slug>`, `fix/<slug>`, `chore/<slug>` or
   `docs/<slug>` (an agent app may impose its own prefix; keep it).
3. **Code and tests.** Reuse the building blocks in `ARCHITECTURE.md`; new
   logic gets tests (`tests/` or `*.test.ts` next to the module).
4. **Docs.** Apply the documentation checklist in
   `.github/copilot-instructions.md`. For a user-facing change, add a
   changelog fragment (next section).
5. **Quality gates.** `make check` must pass. Fix what is red; never bypass a
   gate or raise `scripts/quality_baseline.json`.
6. **Local review, before the first push.** Have a subagent (or a fresh
   session) run the `review` skill on your diff, given the diff, the issue and
   its spec but not your reasoning. Fix every `blocker` and `should`, rerun
   the gates, and repeat until it finds nothing new, for at most 3 rounds
   (ADR-0001): if findings remain after the third, stop and ask the
   maintainer how to proceed. A round here takes minutes; the same finding
   after a push costs a CI run and a review round. (In Claude Code,
   `/code-review` at high effort is a further check, not a replacement: it
   doesn't walk the repository's checklist or the hazard families.) This is
   the author's own check: Copilot code review and the maintainer still
   review the PR.

## 3. Changelog fragment

Don't edit `CHANGELOG.md`. Add one file per user-facing change:
`changelog.d/<issue-or-slug>.<section>.md`, where `<section>` is `added`,
`changed`, `deprecated`, `removed`, `fixed` or `security`. The content is the
entry itself, one or more Markdown bullets in the changelog's voice, e.g.
`changelog.d/503.changed.md`:

```markdown
- **One shared clock helper.** ...
```

`python3 scripts/changelog_fragments.py check` validates them (CI runs it).

## 4. Commit and open the PR

1. Stage intentionally (never `.env`, `frontend/dist`, `precursor/_version.py`,
   a lockfile or the dev database) and commit with a Conventional Commits
   message: `type(scope): summary`, and a body that explains why.
2. Push and open the PR with `gh pr create`, following the PR template. Put
   `Closes #<n>` in the body so the issue closes on merge, and tick **Local
   review** under Verification. The issue moves to `status:in-review` when the
   PR is ready for review: open it as a draft only while work remains, then
   `gh pr ready <n>`.
3. Watch the checks (`gh pr checks`); on a failure read
   `gh run view <id> --log-failed`, fix on the same branch and push. Fix all the
   comments of a review round, then push once: each push starts a new CI run
   and review round.
4. Report the PR URL, its risk label (set by the PR risk workflow) and the
   check status.

## Guardrails

- Don't force-push a shared branch, merge, tag or release.
- Keep the diff on topic; flag unrelated debt instead of fixing it here.
- Stack a PR on another only once the base PR's review has settled: every fix
  to the base has to be merged into the stacked branch and reviewed again.
- If you stop before opening the PR, remove your claim:
  `gh issue edit <n> --remove-assignee @me --remove-label runner:local`.
