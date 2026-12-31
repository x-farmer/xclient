# XClient Agent Guide

Paths are relative to the xclient project root, so this guide works both as a
standalone clone and as `src/xclient` inside x-farmer-dev.

Inside the x-farmer-dev monorepo, the root `AGENTS.md` already covers the shared
rules (Git, delivery, commits, plans, harness): read only the sections below. In
a standalone clone, also read `docs/standards/subproject-workflow.md`.

## Required XClient Reading

Before planning, reviewing, or explaining xclient work, read
`docs/standards/architecture.md`: the module rule, which says what each module
owns and may import and where new behavior goes. A code change goes into its
module, keeps the import direction, and updates the CLI contract table and the
tests that file names.

Before adding or changing code, also read:

1. `docs/standards/python-style.md` — naming, docstrings, type annotations,
   exceptions, CLI, and testing rules.
2. `docs/standards/comment-content-rule.md` — the shared comment-content gate.

## Coding Style

`docs/standards/python-style.md` is the completion gate: before reporting the
work done, review every changed Python file against it by hand (its Agent
執行規則 section).

## API Consumption

XClient consumes APIs that provider components own, and the provider's API
contract is the source of truth: inside the monorepo, find it through the root
`docs/development/api-contracts.md`; in a standalone clone without the
contract, stop and obtain it.

## Validation And Git

- Validate with `skills/validate/SKILL.md` before committing.
- Git follows `docs/standards/git-workflow.md`, run through the gate in
  `skills/prepare-feature-branch/SKILL.md` before the first edit and before
  every push.
