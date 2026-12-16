# Git Collaboration Workflow

This standard defines the Git isolation and freshness rules for developers and
AI agents working on xFarm. Its purpose is to prevent concurrent tasks from
silently sharing state and to ensure that integration decisions use the latest
known `dev` revision. The executable steps are in
`skills/prepare-feature-branch/SKILL.md`; this document holds the rules and
their reasons.

## Invariants

- `origin/dev`, after a successful fetch, is the authoritative development
  base. A local `dev` branch is not evidence that the remote base is current.
- One task has one feature branch and one owner at a time. Separate concurrent
  tasks use separate worktrees.
- A feature branch belongs to one task only. A completed, merged, closed, or
  otherwise unrelated feature branch is never reused for a new task. Git
  ancestry cannot prove a squash or rebase merge, so a branch whose pull
  request is merged or closed counts as completed even when its tip is not an
  ancestor of `origin/dev`.
- Feature-local history is linear: a task branch is refreshed by the
  preparation gate's rebase, never by merging `dev` or another feature branch.
- Development changes are made on feature branches; `dev` and `main` change
  only through merged pull requests.
- A rebase runs only on a clean working tree after the remote refs are
  refreshed. Another task's uncommitted work stays where it is; start a
  separate worktree instead of stashing it.
- The root repository and every affected subproject are separate Git working
  trees. Freshness is established independently in each one.

These invariants reduce accidental overlap; they do not make a branch
permanently current. Another pull request can update `dev` immediately after a
fetch, so the merge-time gate described in [GitHub Merge Gate](#github-merge-gate)
remains the final integration decision.

## Branch Naming

A feature branch keeps one task's work apart from `dev` and `main`; that
separation, not the name, is what this standard protects. Every repository of
the task uses the same branch name.

- When the agent platform names branches itself, for example Cursor's
  `cursor/<task-name>-<suffix>`, use that name as it is.
- Otherwise use `<type>/<task-name>` or `<type>/<developer>/<task-name>`:
  - `<type>` is the Conventional Commits type of the task's primary change,
    such as `feat`, `fix`, `docs`, `ci`, `refactor`, `test`, or `chore`.
  - `<task-name>` is a short kebab-case summary of the task, for example
    `desktop-ux-polish`.
  - `<developer>` is optional and names the human owner; AI agents omit it.

## Issue Links

Every task is tracked by one issue in `x-farmer/x-farmer-dev`, also when it
changes only one subproject, so that the platform board can follow the work
without relying on anyone remembering to link it.

- The developer confirms which open issue is the task's before its branch is
  created; when none matches, one is opened with the agreed scope (Project
  Management in the x-farmer-dev root `AGENTS.md`). The preparation gate
  records the number (`--issue`, see the skill's Task Issue).
- The x-farmer-dev root pull request body contains `Closes #<n>`, so the issue
  closes when the platform owner merges root, which is the task's acceptance.
- Every component pull request body contains `Refs x-farmer/x-farmer-dev#<n>`
  and no closing keyword (`close`, `fix`, `resolve`, or their forms). Component
  pull requests merge before root, and a closing keyword would close the issue
  before the platform owner accepts the task.
- Commit messages never put a closing keyword in front of the task issue: a
  commit that lands on the default branch `dev` closes the issue it names.

Each repository's `pr-issue-reference` workflow warns when a pull request body
lacks the expected reference. It is not a required check and never blocks a
merge; the agent and the pull request template provide the link.

## Checkpoints

The preparation gate runs at three points and refuses unsafe states:

- **Starting a task:** after a fetch, on a clean tree, it creates the branch
  from `origin/dev` without making `origin/dev` its upstream. The new branch is
  `not-ready`: an empty task branch is never published.
- **Resuming a task:** it stops on a dirty tree, a remote-only commit (another
  owner's work), a tip already integrated into `origin/dev`, or a merge commit,
  and rebases onto `origin/dev` when needed. Validation affected by a rebase
  reruns.
- **Before every push:** the same checks, then it prints the one permitted
  `push_command`, bound to the remote state its fetch observed. A failed lease
  means the remote changed after the fetch: fetch again and stop for review,
  because overwriting it would discard someone's work.

Two legitimate rewrites have explicit paths in the skill: a deliberate rewrite
of the task's own published history (`--expect-remote-sha` with the remote SHA
observed before the rewrite) and a server-side rebase such as GitHub's "Update
branch" (`adopt-remote`). Remote commits whose content is absent locally are
another owner's work and always stop the gate.

Only the gate's `push_command` is pushed; the local guards refuse every other
push shape (`--force`, an unscoped lease, a push to `dev` or `main`,
`--no-verify`).

## GitHub Connection

The repositories are private and their remotes use SSH (`git@github.com:...`).
Git reaches GitHub over SSH on port 443 (`ssh.github.com`), because port 22
stalls on several of the networks in use; it never falls back to HTTPS, a
credential helper, or a token in a URL. This applies to Git transport only, not
to `gh`.

Each machine carries this entry in `~/.ssh/config`; adding it changes the
machine, so it waits for the machine owner's yes:

```text
Host github.com
    HostName ssh.github.com
    Port 443
    User git
    IdentityFile ~/.ssh/<key with access to x-farmer>
    IdentitiesOnly yes
```

`IdentitiesOnly` keeps SSH from offering another key first: GitHub accepts any
registered key as its own account, and an account without access to x-farmer
answers "Repository not found". The machine is ready when `ssh -T git@github.com`
greets the account with access and
`timeout 20 git ls-remote --exit-code origin refs/heads/dev` succeeds.

Where the entry is missing and the machine may not change, route one shell
session through port 443 instead:

```bash
n=${GIT_CONFIG_COUNT:-0}
export "GIT_CONFIG_KEY_$n=url.ssh://git@ssh.github.com:443/.insteadOf"
export "GIT_CONFIG_VALUE_$n=git@github.com:"
export GIT_CONFIG_COUNT=$((n + 1))
```

The entry is appended because some agent environments already set
`GIT_CONFIG_*`. The rewrite reaches every Git process started from that shell,
including the gate's `push_command`. If port 443 fails, stop and report the
failure.

`ssh.github.com:443` serves the same host keys as `github.com`. Before its first
use on a machine, add them from the already trusted `github.com` entries:

```bash
ssh-keygen -F github.com | grep -v '^#' \
  | awk '{ $1 = "[ssh.github.com]:443"; print }' >> ~/.ssh/known_hosts
```

When `known_hosts` has no `github.com` entry, compare `ssh-keyscan -p 443
ssh.github.com | ssh-keygen -lf -` with GitHub's published SSH key fingerprints
before trusting the keys.

## Multi-Repository Order

When this repository is used inside the x-farmer-dev monorepo,
multi-repository changes additionally follow the root
`docs/standards/platform-change-protocol.md`, which defines the component-first
commit and pull request order, gitlink conflict resolution, and the final root
integration commit. A root rebase does not update a subproject branch, and a
subproject rebase can change the commit SHA pinned by the root, so gitlinks are
reconciled after any subproject history rewrite.

## GitHub Merge Gate

Agent-side synchronization and local guards are preventive. The intended
merge-time enforcement for `dev` is:

- require pull requests and required status checks;
- require the pull request branch to be up to date with `dev` before merge;
- prohibit direct pushes and force pushes to `dev`, including normal
  administrator workflows unless an explicit break-glass procedure applies;
- require linear history; and
- allow only rebase merges.

Current state: the organization's GitHub plan does not support branch
protection or rulesets for private repositories, so GitHub enforces none of the
pull request, status check, or push rules above. Repository settings do apply:
every platform repository (x-farmer-dev, core, dashboard, desktop, xclient,
client-kit, vscode, and clients) allows only rebase merges and uses `dev` as
its default branch. Until rulesets are available, the platform owner's manual
merge of the root pull request is the final integration gate, and the local
guards described in `skills/guard-git-operations/SKILL.md` are the only
automated enforcement on developer machines.

When concurrent pull-request volume makes repeated author-side rebases costly,
prefer a GitHub merge queue. Before enabling it, every required GitHub Actions
workflow must handle the `merge_group` event so the queued revision receives
the same required checks.
