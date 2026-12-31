# XClient Agent Skills

Each skill is `skills/<name>/SKILL.md`, with optional `scripts/`; its
`description` says when to use it, and paths inside it are relative to the
XClient project root. Adding a skill follows
`docs/standards/ai-development-harness.md`: write the steps only in the
canonical `SKILL.md`, add a row below, and run the root `skills/sync-dev-harness`
to generate the tool adapters.

| Skill | Purpose | Path |
| --- | --- | --- |
| build-image | Build, tag, or push the XClient OCI image `ghcr.io/x-farmer/xclient` with the git-derived tag. | `skills/build-image/SKILL.md` |
| guard-git-operations | Install or check the local Git guards (pre-push hook and agent command policy); synchronized from the root harness. | `skills/guard-git-operations/SKILL.md` |
| prepare-feature-branch | Start, resume, or push feature work from the latest `origin/dev`; synchronized from the root harness. | `skills/prepare-feature-branch/SKILL.md` |
| validate | Run the frozen dependency sync and XClient tests before committing or in component CI. | `skills/validate/SKILL.md` |
