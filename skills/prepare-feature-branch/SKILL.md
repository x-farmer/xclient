---
name: prepare-feature-branch
description: Start or resume x-farmer feature work from the latest origin/dev while enforcing clean-tree, task-lifecycle, linear-history, and safe-push rules.
---

# Prepare Feature Branch

Run this gate before the first edit of a new or resumed task and before every
push. It is a freshness, lifecycle, linear-history, and isolation gate; it
leaves committing, pushing, conflict resolution, and deciding which task a
branch belongs to to you. The rules and their reasons are in
`docs/standards/git-workflow.md`. When the fetch fails or hangs, follow GitHub
Connection there.

## Task Issue

Every task is tracked by one issue in `x-farmer/x-farmer-dev`, also when it
changes only one subproject (Issue Links in `docs/standards/git-workflow.md`).
Before creating the branch:

1. Search the open issues for the task:

   ```bash
   gh issue list -R x-farmer/x-farmer-dev --state open --search "<keywords>" \
     --json number,title,url
   ```

2. Show the developer the likely match and get an explicit confirmation of the
   issue number; when several could match, let the developer choose.
3. When none matches, open one with the scope agreed with the developer, as
   Project Management in the x-farmer-dev root `AGENTS.md` describes. Without
   write access, have the xfarm PM agent open it and wait for the number.

   ```bash
   gh issue create -R x-farmer/x-farmer-dev --title "<summary>" --body-file <file>
   ```

   If the developer declines an issue, continue without `--issue` and mention
   the missing link when delivering.

Pass the confirmed number to the gate with `--issue <n>` (`51`, `#51`, and
`x-farmer/x-farmer-dev#51` are accepted). The gate records it only after a
successful run, in this clone's Git configuration as `branch.<branch>.issue`,
and prints it as `issue=<n>` on every later run, including the run before push;
`issue=-` means none is recorded. The record is local to the clone, so pass
`--issue` again when resuming on another machine; a later `--issue` replaces a
wrong number. Inside the x-farmer-dev monorepo, pass it to the root gate and to
each `--repo src/<project>` gate of the task.

## New Task

Confirm that the current branch is `dev`, `main`, or detached and that the
working tree contains no changes owned by another task. Confirm the task issue
as described above. Choose a unique branch name for the task that follows the
Branch Naming section of `docs/standards/git-workflow.md`, then run from the
applicable Git working tree:

```bash
python3 skills/prepare-feature-branch/scripts/prepare-feature-branch.py \
  --branch <branch> --issue <n>
```

The script fetches first, rejects dirty state or branch-name collisions, and
creates the feature branch from the fetched `origin/dev` without making
`origin/dev` its upstream.

Every gate run also checks the local Git guards of the repository it prepares,
as `install-git-hooks.py --check` does, and prints a `WARNING: local Git guards
are inactive` line on stderr when they are missing. Then run
`python3 skills/guard-git-operations/scripts/install-git-hooks.py` from the
repository root to install the pre-push hook in every checkout before going on.

The empty branch is returned as `push_mode=not-ready` with no push command.
After the first task commit is validated, rerun the gate and use its
`create-only` push command when the task is delivered. The empty expected lease rejects a branch claimed
by another machine after the fetch.

If the current feature branch belongs to a completed or different task, do not
reuse it. Return to a clean base checkout or create a separate worktree from
`origin/dev`, then run the new-task flow there.

## Resume Current Task

While already on the feature branch owned by the current task, run:

```bash
python3 skills/prepare-feature-branch/scripts/prepare-feature-branch.py
```

The script always fetches before evaluating freshness. It stops on a dirty
tree, a remote-only feature commit, a local or remote feature tip already
integrated into `origin/dev`, or any merge commit in feature-local history. If
`origin/dev` is not already an ancestor of `HEAD`, it rebases the branch onto
that fetched base.

If rebase reports conflicts, preserve the conflict state, explain the affected
paths, and resolve them only within the current task's scope. Rerun the relevant
validation after the rebase completes.

If the gate prints `issue=-` and the developer has not declined an issue for
this task, confirm it as described in Task Issue and rerun with `--issue <n>`.

## Other Working Trees

The default repository is the current checkout. When this repository is the
x-farmer-dev root, pass an affected submodule path explicitly:

```bash
python3 skills/prepare-feature-branch/scripts/prepare-feature-branch.py \
  --repo src/<project> --branch <branch> --issue <n>
```

Run the gate independently for every affected Git working tree. Prepare the
root branch before moving subproject branches so submodule state does not make
the root appear dirty during its initial gate.

## Deliberate Rewrites And Remote Rebases

The gate refuses to overwrite a remote feature branch that is not an ancestor
of local HEAD. Two legitimate situations need an explicit path:

- A deliberate local rewrite of published history, such as collapsing the root
  branch into one integration commit or resuming after a rebase whose push was
  interrupted. Record the remote feature SHA observed before the rewrite and
  rerun with `--expect-remote-sha <sha>`. The gate proceeds only when the fetched
  remote branch still equals that SHA and emits a force-with-lease bound to it.
  Never pass a SHA you did not observe before your own rewrite.
- A rebase performed on the server, such as GitHub's "Update branch" with
  rebase. When the remote branch carries exactly the same patches as local HEAD
  on the newer `origin/dev`, the gate reports `action=adopt-remote` and an
  `adopt_command` that moves local HEAD to the remote SHA. Run that command, then
  rerun the gate.

Remote commits whose content is absent locally always stop the gate.

## Before Push

After committing and before every push, rerun the resume command in the working
tree being pushed. If it rebases any commit, rerun the validation appropriate
to that project before pushing.

The gate prints `push_mode`, `push_expected_sha`, and the exact `push_command`
permitted by the fetched state, and the task issue as `issue`. Use `--json`
for machine-readable output. When the push is authorized (delivery is part of
the task once its work is done and validated, unless the owner asked for a plan
only or not to push), execute only the emitted command:

- `create-only`: first publication with an empty expected lease;
- `fast-forward`: normal push with an explicit destination ref;
- `force-with-lease`: a rebase rewrote published history, using the exact
  fetched feature SHA; or
- `up-to-date`: no push is needed and `push_command=-`.

A newly created branch with no task commit reports `not-ready` and also has no
push command. `adopt-remote` has no push command; run its `adopt_command`
instead.

If the remote feature branch has changed since the fetch, the lease fails. Fetch,
stop, and review the remote change; the guards refuse `--force` and any other
push shape.

## Safety Stops

Stop without changing local history when:

- the fetch fails or `origin/dev` is unavailable;
- the working tree is dirty;
- the requested branch already exists locally or remotely;
- the current branch is not owned by the current task;
- the local or remote feature tip is already integrated into `origin/dev`;
- feature-local history contains a merge commit;
- the remote feature branch contains content absent locally;
- `--expect-remote-sha` does not match the fetched remote feature SHA; or
- a rebase would affect work outside the task's scope.

Git cannot identify squash- or rebase-merged pull requests from ancestry alone.
If the associated pull request is merged or closed, treat the branch as
completed and start a new task branch even when this local gate cannot infer it.
