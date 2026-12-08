#!/usr/bin/env python3
"""Compute content fingerprints that let CI reuse results across commits with equal content."""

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

EXCLUDE_FILE = "ci/fingerprint-exclude.txt"
PIN_FILES = ("package.json", "package-lock.json")

# Build inputs whose references to an excluded path would let that path reach an
# image, a package, or a validator. Workflows, tests, and Python sources are not
# scanned: their path mentions are messages and fixtures, and the guard must stay
# free of false alarms to be trusted. Comment lines are ignored.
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
GO_EMBED = re.compile(r"^\s*//go:embed\s+(.+)$")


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


def parse_rules(text: str) -> list[tuple[bool, re.Pattern[str]]]:
    """Return (excluded, regex) rules; a leading `!` re-includes a path."""
    rules = []
    for line in text.splitlines():
        stripped = line.split("#", 1)[0].strip()
        if not stripped:
            continue
        negated = stripped.startswith("!")
        rules.append((not negated, pattern_regex(stripped.lstrip("!"))))
    return rules


def is_excluded(path: str, rules: list[tuple[bool, re.Pattern[str]]]) -> bool:
    """The last matching rule wins; the exclusion list itself is never excluded."""
    if path == EXCLUDE_FILE:
        return False
    excluded = False
    for verdict, regex in rules:
        if regex.match(path):
            excluded = verdict
    return excluded


def read_rules(repo: Path, commit: str) -> list[tuple[bool, re.Pattern[str]]]:
    """Read the list from the commit itself so a fingerprint never depends on the worktree."""
    try:
        return parse_rules(git(repo, "show", f"{commit}:{EXCLUDE_FILE}"))
    except subprocess.CalledProcessError:
        return []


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


def fingerprint(
    repo: Path, commit: str = "HEAD", paths: list[str] | None = None, normalize_pin: str = ""
) -> str:
    """sha256 over `<mode> <object> <path>` of every non-excluded entry, optionally limited to paths.

    Gitlinks are skipped: a rebase merge changes their SHA without changing content, and
    each component's own fingerprint stands for its content.
    """
    rules = read_rules(repo, commit)
    lines = []
    for mode, object_id, path in tree_entries(repo, commit):
        if mode == "160000" or is_excluded(path, rules):
            continue
        if paths and not any(path == prefix or path.startswith(prefix.rstrip("/") + "/") for prefix in paths):
            continue
        if normalize_pin and path in PIN_FILES:
            object_id = normalized_pin_digest(repo, commit, path, normalize_pin)
        lines.append(f"{mode} {object_id} {path}")
    return hashlib.sha256("\n".join(sorted(lines)).encode()).hexdigest()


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


def check_exclusions(repo: Path, commit: str = "HEAD") -> list[str]:
    """Report build inputs that reference an excluded tracked path."""
    rules = read_rules(repo, commit)
    excluded = sorted(
        path for mode, _object, path in tree_entries(repo, commit) if mode != "160000" and is_excluded(path, rules)
    )
    if not excluded:
        return []
    problems = []
    patterns = [arg for path in excluded for arg in ("-e", path)]
    consumers = grep(repo, commit, ["-F", *patterns], CONSUMER_PATHSPECS)
    for path, number, text in consumers:
        if is_excluded(path, rules) or text.lstrip().startswith("#"):
            continue
        content = text.split(" #", 1)[0]
        for item in excluded:
            if re.search(rf"(?<![\w./-]){re.escape(item)}(?![\w-])", content):
                problems.append(f"{path}:{number} reads excluded path {item}")
    for path, number, text in grep(repo, commit, ["-E", r"^\s*//go:embed\s"], (":(glob)**/*.go",)):
        match = GO_EMBED.match(text)
        directory = path.rsplit("/", 1)[0] + "/" if "/" in path else ""
        for token in match.group(1).split() if match else []:
            target = pattern_regex(directory + token.strip('"'))
            for item in excluded:
                if target.match(item) or item.startswith(directory + token.rstrip("/") + "/"):
                    problems.append(f"{path}:{number} embeds excluded path {item}")
    return problems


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
    compute.add_argument("--path", action="append", default=[], help="limit to a path prefix")
    compute.add_argument("--normalize-pin", default="", help="e.g. x-farmer/client-kit")
    check = sub.add_parser("check", help="fail when a build input is excluded")
    check.add_argument("--repo", type=Path, default=Path.cwd())
    check.add_argument("--commit", default="HEAD")
    evidence = sub.add_parser("record-evidence", help="prove a merge commit reuses a tested head")
    evidence.add_argument("--repo", type=Path, default=Path.cwd())
    evidence.add_argument("--commit", default="HEAD")
    evidence.add_argument("--slug", default=os.environ.get("GITHUB_REPOSITORY", ""))
    evidence.add_argument("--check-name", required=True)
    arguments = parser.parse_args()

    if arguments.command == "compute":
        print(fingerprint(arguments.repo, arguments.commit, arguments.path, arguments.normalize_pin))
        return 0
    if arguments.command == "check":
        problems = check_exclusions(arguments.repo, arguments.commit)
        for problem in problems:
            print(f"ERROR: {problem}; remove it from {EXCLUDE_FILE} or re-include it with !", file=sys.stderr)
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
