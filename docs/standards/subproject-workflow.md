# Subproject Workflow

Shared rules for every x-farmer component repository, synchronized from
x-farmer-dev (change it there). Inside the x-farmer-dev monorepo, the root
`AGENTS.md` already covers them; read this file in a standalone clone.

## Git

- Before starting or resuming a task, and before every push, run the gate in
  `skills/prepare-feature-branch/SKILL.md`; the rules and their reasons are in
  [`git-workflow.md`](git-workflow.md). When the gate warns that the local Git
  guards are inactive, run
  `python3 skills/guard-git-operations/scripts/install-git-hooks.py` to
  install them.
- Work only on the task's feature branch. Push only the exact `push_command`
  the gate prints; when a lease or fast-forward check fails, fetch and stop for
  review. Keep history linear: rebase onto `origin/dev`, no merge commits, and
  a separate worktree instead of a stash. Leave `--force` and `--no-verify`
  unused. Cursor and Claude Code hooks enforce these rules; Codex relies on
  this list and the pre-push hook.
- Every task has one issue in `x-farmer/x-farmer-dev`. This repository's pull
  request body says `Refs x-farmer/x-farmer-dev#<n>` and never uses a closing
  keyword, because component pull requests merge before the root pull request
  that closes the issue (Issue Links in [`git-workflow.md`](git-workflow.md)).
  A contributor without the x-farmer-dev monorepo asks the maintainers for the
  issue number.
- Pull requests target `dev`. A component pull request merges only after the
  root integration pull request that pins it is green and the user has
  confirmed their manual verification of it, and then only with rebase. The
  root repository records the platform revision.

## Validation, plans, and commits

- Validate with `skills/validate/SKILL.md` before committing. It proves only
  this revision; the
  platform change is complete when an x-farmer-dev root revision pins this
  commit and passes root platform CI.
- A task's plan draft follows
  [`docs/plans/manuscripts/README.md`](../plans/manuscripts/README.md).
- Commit messages follow
  [`conventional-commits.md`](conventional-commits.md), in English, with the
  `Refs` footer above.
- Skills are indexed in `skills/README.md`. Before changing agent
  instructions, standards, or adapters, read
  [`ai-development-harness.md`](ai-development-harness.md).
