---
name: guard-git-operations
description: Install or check the local x-farmer Git guards (pre-push hook and agent command policy), or look up why a guard refused a command.
disable-model-invocation: true
---

# Guard Git Operations

GitHub cannot enforce branch protection for these private repositories, so two
local layers enforce `docs/standards/git-workflow.md` on developer machines.
When a guard refuses a command, use the compliant path its message names,
usually the exact command emitted by
`skills/prepare-feature-branch/scripts/prepare-feature-branch.py`.

## Pre-Push Hook

`skills/guard-git-operations/hooks/pre-push` runs for every `git push`, from any
tool or from a human, once `core.hooksPath` points at it. It rejects:

- pushes to `dev` or `main`;
- a pushed branch that does not contain the last fetched `origin/dev`;
- merge commits between `origin/dev` and the pushed commit; and
- in a repository with submodules, a gitlink that no remote branch of that
  component contains.

Check and install from the repository root:

```bash
python3 skills/guard-git-operations/scripts/install-git-hooks.py --check
python3 skills/guard-git-operations/scripts/install-git-hooks.py
```

The installer configures this checkout and every initialized submodule with the
relative hooks path, so each checkout uses its own copy of the hook. A
submodule checked out at a revision that predates the hook runs no hook until
it is updated. The installer refuses to replace a different `core.hooksPath` or
to hide existing custom hooks unless `--force` is given. `core.hooksPath` is
shared by every worktree of the same repository.

## Agent Command Policy

`skills/guard-git-operations/scripts/guard-command.py` holds the policy. The
harness synchronization tool generates its adapters: `.cursor/hooks.json`
(`beforeShellExecution` and `beforeMCPExecution`) and `.claude/settings.json`
(`PreToolUse` for Bash and for GitHub MCP tools). Change the script, not the
adapters.

- **Denied:**
  - merging an `x-farmer/x-farmer-dev` pull request, through `gh pr merge` or
    the GitHub MCP `merge_pull_request`, and merging any pull request through
    `gh api`;
  - a component merge without rebase bound to the tested head
    (`gh pr merge --rebase --match-head-commit <sha>`, or MCP
    `merge_method: rebase` with `expectedHeadSha`), and `--squash`, `--merge`,
    or `--admin`;
  - creating a pull request without base `dev`, or editing one to another base,
    through `gh` or MCP;
  - `git push` with `--force`, `-f`, a `+` refspec, a lease that does not name
    both the ref and its expected SHA, `--no-verify`, `--mirror`, `--all`, no
    explicit refspec, or `dev`/`main` as the destination, and MCP file writes
    (`push_files`, `create_or_update_file`, `delete_file`) to `dev` or `main`;
  - overriding `core.hooksPath` with `git -c`;
  - `git merge` without `--ff-only`, `git pull` without `--ff-only` or
    `--rebase`, and `git stash` other than `list` or `show`; and
  - `git commit` or `git rebase` on `dev`, `main`, or a detached HEAD when no
    rebase, merge, or cherry-pick is in progress.
- **Requires confirmation:** `git reset --hard`, `git clean -f`, deleting a
  branch, and discarding paths with `git checkout` or `git restore`.

The policy reads only the command text, the MCP arguments, and local repository
state; command substitution and similar shell tricks can evade it. The pre-push
hook is the backstop for every push. Codex has no equivalent hook and relies on
the pre-push hook and the written Git rules that `AGENTS.md` routes to.
