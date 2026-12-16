#!/usr/bin/env python3
"""Compute content fingerprints that let CI reuse results across commits with equal code."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

CODE_PATHS_FILE = "ci/code-paths.txt"
# The key tool itself: CI runs it in every repository, and synchronizing a new
# copy must not rerun a component's validation or rebuild its images.
KEY_TOOL = "ci/fingerprint.py"
PIN_FILES = ("package.json", "package-lock.json")

# Build inputs whose references to a path outside the code paths would let that
# path reach an image, a package, or a validator. Tests and Python sources are
# not scanned: their path mentions are messages and fixtures, and the guard must
# stay free of false alarms to be trusted. Comment lines are ignored.
CONSUMER_PATHSPECS = (
    ":(glob)**/Dockerfile*",
    ":(glob)**/docker-compose*.yml",
    ":(glob)**/docker-compose*.yaml",
    ":(glob)**/Makefile",
    ":(glob)**/pyproject.toml",
    ":(glob)**/package.json",
    ":(glob)deployment/**/*.sh",
    ":(glob)deployment/**/*.yml",
    ":(glob)deployment/**/*.yaml",
    ":(glob)deployment/**/*.conf",
    ":(glob)skills/validate/**/*.sh",
    ":(glob)skills/validate-platform-change/**/*.sh",
    ":(exclude,glob)**/tests/**",
)
# The workflow jobs whose results CI reuses by key. Other jobs, such as root
# `harness`, run every time and may read any path. A workflow a repository does
# not have is skipped, so one table serves root and every component.
KEYED_JOBS = {
    ".github/workflows/platform-ci.yml": ("component-validation", "build-images", "platform-e2e"),
    ".github/workflows/ci.yml": ("validate",),
}
GO_EMBED = re.compile(r"^\s*//go:embed\s+(.+)$")
SUBMODULE_PATH = re.compile(r"(?<![\w./$-])src/([A-Za-z0-9_-]+)/([\w./-]*[\w-])")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def pattern_regex(pattern: str) -> re.Pattern[str]:
    """`**/` matches zero or more directories, `**` crosses `/`, `*` does not."""
    parts = []
    index = 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            parts.append(".*")
            index += 2
        elif pattern[index] == "*":
            parts.append("[^/]*")
            index += 1
        else:
            parts.append(re.escape(pattern[index]))
            index += 1
    return re.compile("".join(parts) + r"\Z")


def parse_code_paths(text: str) -> list[str]:
    """Entries of a code-paths list: `dir/` is a directory, a glob has `*`, anything else is a file."""
    entries = []
    for line in text.splitlines():
        stripped = line.split("#", 1)[0].strip()
        if stripped:
            entries.append(stripped)
    return entries


def entry_matches(entry: str, path: str) -> bool:
    if "*" in entry:
        return bool(pattern_regex(entry).match(path))
    if entry.endswith("/"):
        return path.startswith(entry)
    return path == entry


def is_code(path: str, entries: list[str] | None) -> bool:
    """Without a list every path counts; the list itself always counts."""
    if entries is None or path == CODE_PATHS_FILE:
        return True
    return any(entry_matches(entry, path) for entry in entries)


def read_code_paths(repo: Path, commit: str) -> list[str] | None:
    """Read the list from the commit itself so a fingerprint never depends on the worktree."""
    try:
        return parse_code_paths(git(repo, "show", f"{commit}:{CODE_PATHS_FILE}"))
    except subprocess.CalledProcessError:
        return None


def tree_entries(repo: Path, commit: str) -> list[tuple[str, str, str]]:
    entries = []
    for line in git(repo, "ls-tree", "-r", "--full-tree", commit).splitlines():
        meta, path = line.split("\t", 1)
        mode, _kind, object_id = meta.split()
        entries.append((mode, object_id, path))
    return entries


def normalized_pin_digest(repo: Path, commit: str, path: str, pin: str) -> str:
    """Hash a manifest with the pinned commit of `pin` replaced, so moving the pin changes nothing."""
    content = git(repo, "show", f"{commit}:{path}")
    spec = re.compile(rf"({re.escape(pin)}(?:\.git)?#)[0-9a-f]{{40}}")
    return "normalized:" + hashlib.sha256(spec.sub(r"\1PINNED", content).encode()).hexdigest()


def under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix.rstrip("/") + "/")


def uncovered_paths(files: list[str], entries: list[str] | None, paths: list[str]) -> list[str]:
    """Key paths that select no tracked file, or a file outside the code paths.

    Either would freeze a key limited to that path: its content could change
    without changing the key.
    """
    problems = []
    for prefix in paths:
        selected = [path for path in files if under(path, prefix)]
        if not selected:
            problems.append(f"{prefix} selects no tracked file")
        problems.extend(f"{prefix} selects {path}, which is not in {CODE_PATHS_FILE}" for path in selected if not is_code(path, entries))
    return problems


def fingerprint(
    repo: Path, commit: str = "HEAD", paths: list[str] | None = None, normalize_pin: str = ""
) -> str:
    """sha256 over `<mode> <object> <path>` of every code entry, optionally limited to paths.

    Gitlinks are skipped: a rebase merge changes their SHA without changing content, and
    each component's own fingerprint stands for its content. A limiting path must lie
    inside the code paths; otherwise this raises ValueError.
    """
    entries = read_code_paths(repo, commit)
    tree = [entry for entry in tree_entries(repo, commit) if entry[0] != "160000"]
    if paths:
        problems = uncovered_paths([path for _mode, _object, path in tree], entries, paths)
        if problems:
            raise ValueError("; ".join(problems))
    lines = []
    for mode, object_id, path in tree:
        if not is_code(path, entries):
            continue
        if paths and not any(under(path, prefix) for prefix in paths):
            continue
        if normalize_pin and path in PIN_FILES:
            object_id = normalized_pin_digest(repo, commit, path, normalize_pin)
        lines.append(f"{mode} {object_id} {path}")
    return hashlib.sha256("\n".join(sorted(lines)).encode()).hexdigest()


def job_lines(workflow: str, job: str) -> list[tuple[int, str]]:
    """(line number, text) of one top-level job in a workflow, up to the next job.

    Trailing blank and comment lines belong to whatever follows. Raises ValueError
    when the workflow has no such job.
    """
    lines = workflow.splitlines()
    start = lines.index(f"  {job}:")
    end = next(
        (index for index in range(start + 1, len(lines)) if re.match(r"  [A-Za-z0-9_-]+:\s*$", lines[index])),
        len(lines),
    )
    body = list(enumerate(lines[start:end], start=start + 1))
    while body and (not body[-1][1].strip() or body[-1][1].lstrip().startswith("#")):
        body.pop()
    return body


def job_definition(workflow: str, job: str) -> str:
    return "\n".join(text for _number, text in job_lines(workflow, job))


def grep(repo: Path, commit: str, args: list[str], pathspecs: tuple[str, ...]) -> list[tuple[str, int, str]]:
    """Run one `git grep -n` over the commit; return (path, line number, text)."""
    result = subprocess.run(
        ["git", "-C", str(repo), "grep", "-n", "-I", *args, commit, "--", *pathspecs],
        capture_output=True,
        text=True,
    )
    if result.returncode not in (0, 1):
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    hits = []
    for line in result.stdout.splitlines():
        _commit, path, number, text = line.split(":", 3)
        hits.append((path, int(number), text))
    return hits


def mentioned(text: str, candidates: list[str]) -> list[str]:
    content = text.split(" #", 1)[0]
    return [
        item
        for item in candidates
        if item in content and re.search(rf"(?<![\w./-]){re.escape(item)}(?![\w-])", content)
    ]


def keyed_job_lines(repo: Path, commit: str) -> list[tuple[str, int, str]]:
    """(workflow, line number, text) of every keyed job this commit defines."""
    found = []
    for workflow, jobs in KEYED_JOBS.items():
        try:
            text = git(repo, "show", f"{commit}:{workflow}")
        except subprocess.CalledProcessError:
            continue
        for job in jobs:
            try:
                found.extend((workflow, number, line) for number, line in job_lines(text, job))
            except ValueError:
                continue
    return found


def submodule_problems(repo: Path, commit: str, gitlinks: dict[str, str], hits: list[tuple[str, int, str]]) -> list[str]:
    """Report references to `src/<project>/<path>` that the pinned component does not count as code.

    A component that is not checked out at its pinned commit cannot be checked here;
    its own CI checks its list.
    """
    cache: dict[str, tuple[list[str] | None, set[str]] | None] = {}
    problems = []
    for path, number, text in hits:
        if text.lstrip().startswith("#"):
            continue
        for project, inner in SUBMODULE_PATH.findall(text.split(" #", 1)[0]):
            sha = gitlinks.get(f"src/{project}")
            if not sha:
                continue
            if project not in cache:
                component = repo / "src" / project
                try:
                    files = {item for mode, _object, item in tree_entries(component, sha) if mode != "160000"}
                    cache[project] = (read_code_paths(component, sha), files)
                except (subprocess.CalledProcessError, OSError):
                    cache[project] = None
            known = cache[project]
            if known is None or inner == KEY_TOOL or inner not in known[1] or is_code(inner, known[0]):
                continue
            problems.append(f"{path}:{number} reads src/{project}/{inner}, which is not in src/{project}/{CODE_PATHS_FILE}")
    return problems


def check_code_paths(repo: Path, commit: str = "HEAD") -> list[str]:
    """Report build inputs and keyed workflow jobs that read a tracked path outside the code paths."""
    entries = read_code_paths(repo, commit)
    tree = tree_entries(repo, commit)
    gitlinks = {path: object_id for mode, object_id, path in tree if mode == "160000"}
    outside = sorted(path for mode, _object, path in tree if mode != "160000" and path != KEY_TOOL and not is_code(path, entries))
    jobs = [hit for hit in keyed_job_lines(repo, commit) if not hit[2].lstrip().startswith("#")]

    def consumers(pattern: list[str]) -> list[tuple[str, int, str]]:
        return [
            hit
            for hit in grep(repo, commit, pattern, CONSUMER_PATHSPECS)
            if is_code(hit[0], entries) and not hit[2].lstrip().startswith("#")
        ]

    problems = []
    if outside:
        readers = consumers(["-F", *(arg for path in outside for arg in ("-e", path))])
        for path, number, text in [*readers, *jobs]:
            problems.extend(f"{path}:{number} reads {item}, which is not in {CODE_PATHS_FILE}" for item in mentioned(text, outside))
        for path, number, text in grep(repo, commit, ["-E", r"^\s*//go:embed\s"], (":(glob)**/*.go",)):
            match = GO_EMBED.match(text)
            directory = path.rsplit("/", 1)[0] + "/" if "/" in path else ""
            for token in match.group(1).split() if match else []:
                target = pattern_regex(directory + token.strip('"'))
                for item in outside:
                    if target.match(item) or item.startswith(directory + token.rstrip("/") + "/"):
                        problems.append(f"{path}:{number} embeds {item}, which is not in {CODE_PATHS_FILE}")
    if gitlinks:
        readers = consumers(["-E", r"src/[A-Za-z0-9_-]+/"])
        problems.extend(submodule_problems(repo, commit, gitlinks, [*readers, *jobs]))
    return problems


def unmatched_entries(repo: Path, commit: str = "HEAD") -> list[str]:
    """Entries that match no tracked file: a typo, or a directory a build will read once it exists."""
    entries = read_code_paths(repo, commit) or []
    files = [path for mode, _object, path in tree_entries(repo, commit) if mode != "160000"]
    return [entry for entry in entries if not any(entry_matches(entry, path) for path in files)]


def github_json(path: str) -> object:
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    token = os.environ.get("GITHUB_TOKEN", "")
    request = urllib.request.Request(
        f"{api}{path}",
        headers={
            "Accept": "application/vnd.github+json",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def merged_head_evidence(repo: Path, slug: str, commit: str, check_name: str) -> tuple[str, str]:
    """Return (fingerprint, evidence) when the pull request merged as `commit` passed `check_name`
    on a head with the same fingerprint; raise LookupError otherwise."""
    sha = git(repo, "rev-parse", commit).strip()
    pulls = [pull for pull in github_json(f"/repos/{slug}/commits/{sha}/pulls") if pull.get("merged_at")]
    if not pulls:
        raise LookupError(f"no merged pull request for {sha}")
    pull = pulls[0]
    head = pull["head"]["sha"]
    runs = github_json(f"/repos/{slug}/commits/{head}/check-runs?check_name={check_name}&per_page=50")
    if not any(run.get("conclusion") == "success" for run in runs.get("check_runs", [])):
        raise LookupError(f"{check_name} did not pass on #{pull['number']} head {head}")
    try:
        git(repo, "fetch", "--quiet", "--depth=1", "origin", f"refs/pull/{pull['number']}/head")
    except subprocess.CalledProcessError as error:
        raise LookupError(f"cannot fetch #{pull['number']} head {head}: {error.stderr.strip()}") from error
    merged = fingerprint(repo, sha)
    tested = fingerprint(repo, head)
    if merged != tested:
        raise LookupError(f"#{pull['number']} head {head} fingerprint {tested[:12]} differs from {merged[:12]}")
    return merged, f"#{pull['number']} head {head} passed {check_name}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    compute = sub.add_parser("compute", help="print the fingerprint of a commit")
    compute.add_argument("--repo", type=Path, default=Path.cwd())
    compute.add_argument("--commit", default="HEAD")
    compute.add_argument("--path", action="append", default=[], help="limit to a path prefix inside the code paths")
    compute.add_argument("--normalize-pin", default="", help="e.g. x-farmer/client-kit")
    check = sub.add_parser("check", help=f"fail when a build input reads a path outside {CODE_PATHS_FILE}")
    check.add_argument("--repo", type=Path, default=Path.cwd())
    check.add_argument("--commit", default="HEAD")
    evidence = sub.add_parser("record-evidence", help="prove a merge commit reuses a tested head")
    evidence.add_argument("--repo", type=Path, default=Path.cwd())
    evidence.add_argument("--commit", default="HEAD")
    evidence.add_argument("--slug", default=os.environ.get("GITHUB_REPOSITORY", ""))
    evidence.add_argument("--check-name", required=True)
    arguments = parser.parse_args()

    if arguments.command == "compute":
        try:
            print(fingerprint(arguments.repo, arguments.commit, arguments.path, arguments.normalize_pin))
        except ValueError as error:
            print(f"ERROR: {error}", file=sys.stderr)
            return 1
        return 0
    if arguments.command == "check":
        if read_code_paths(arguments.repo, arguments.commit) is None:
            print(f"WARNING: no {CODE_PATHS_FILE}; every tracked file counts as code", file=sys.stderr)
        for entry in unmatched_entries(arguments.repo, arguments.commit):
            print(f"WARNING: {CODE_PATHS_FILE} entry {entry} matches no tracked file", file=sys.stderr)
        problems = check_code_paths(arguments.repo, arguments.commit)
        for problem in problems:
            print(f"ERROR: {problem}; add it to that list", file=sys.stderr)
        return 1 if problems else 0
    try:
        value, detail = merged_head_evidence(arguments.repo, arguments.slug, arguments.commit, arguments.check_name)
    except (LookupError, OSError, ValueError) as error:
        # The caller treats any failure as "record nothing"; the message is the
        # only trace of why dev did not get the record.
        print(f"::warning::fingerprint: no reusable evidence: {error}", file=sys.stderr)
        return 3
    print(f"fingerprint: {detail}", file=sys.stderr)
    print(value)
    return 0


if __name__ == "__main__":
    sys.exit(main())
