"""Cap agent-authored files at 5,000 tokens (bytes / 4) with a ratchet for legacy files.

The baseline records every covered file over LIMIT_BYTES with a non-increasing entry.
Both modes compute the expected baseline from the whole tree: a file over the
cap needs an earlier allowance (followed through renames) and may exceed
its entry by at most SLACK_BYTES. A new allowance is granted only to an unchanged file that the earlier
revision's own policy did not cover, so a coverage change can record existing
files. Python files are measured without their import statements (including those in
embedded Python source strings), so moving a name to another module is not
growth. `--staged` (pre-commit) checks the index
against HEAD and stages the expected baseline. `--base REF` (CI) checks HEAD against REF and requires the
committed baseline to equal the expected one, so a branch cannot raise or keep
a stale limit. `--write-baseline` records every oversized covered file in the
work tree.
"""

from __future__ import annotations

import argparse
from fnmatch import fnmatch
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
from typing import Callable
import ast
import textwrap


LIMIT_BYTES = 20_000
SLACK_BYTES = 500
BASELINE = "apps/api/scripts/file_size_baseline.json"
SCRIPT = "apps/api/scripts/check_file_size.py"
COVERED_SUFFIXES = frozenset(
    {".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".css", ".html",
     ".sh", ".sql", ".md", ".mdx", ".yml", ".yaml", ".toml", ".tf"}
)
# Generated, vendored, release-tool-owned, or data files. Lockfiles, JSON, CSV,
# and binaries are already outside COVERED_SUFFIXES.
EXCLUDED = (
    # Canon docs are read by section, not whole; review keeps them compact.
    "architecture.md",
    "architecture/*",
    "spec.md",
    "DESIGN.md",
    "CHANGELOG.md",
    "contracts/api/openapi.yaml",
    "apps/app/lib/aiw/api-schema.d.ts",
    "apps/app/.agents/*",
    "apps/app/public/*",
    "apps/api/alembic/versions/*_baseline.py",
    "*/fixtures/*",
    # Frozen data: the Recovery Day pack is a study baseline, and no byte of it may change.
    "examples/assessments/mint-manifests/ai-fluency-recovery-day-v3/materials/attempt_*/reviewer/facilitator_key.md.metadata.yaml",
)


def covered(path: str) -> bool:
    if any(fnmatch(path, pattern) for pattern in EXCLUDED):
        return False
    name = PurePosixPath(path).name
    return (
        name == "Makefile"
        or name.startswith("Dockerfile")
        or path.startswith(".githooks/")
        or PurePosixPath(path).suffix in COVERED_SUFFIXES
    )


def git(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True, input=stdin).stdout


def read_baseline(revision: str) -> dict[str, int] | None:
    """Read the baseline at a revision (`:` is the index); None if it is absent there."""
    result = subprocess.run(["git", "show", f"{revision}{BASELINE}"], capture_output=True, text=True)
    return json.loads(result.stdout) if result.returncode == 0 else None


def read_policy(revision: str) -> Callable[[str], bool] | None:
    """Load `covered` from this script at a revision; None if the script is absent there."""
    result = subprocess.run(["git", "show", f"{revision}{SCRIPT}"], capture_output=True, text=True)
    if result.returncode != 0:
        return None
    namespace: dict[str, object] = {"__name__": "prior_check_file_size"}
    exec(compile(result.stdout, f"{revision}{SCRIPT}", "exec"), namespace)  # Safe to exec: this repository's own script at that revision.
    policy = namespace.get("covered")
    return policy if callable(policy) else None


def write_baseline(baseline: dict[str, int]) -> None:
    Path(BASELINE).parent.mkdir(parents=True, exist_ok=True)
    Path(BASELINE).write_text(json.dumps(dict(sorted(baseline.items())), indent=1) + "\n")


def measure(path: str, content: bytes) -> int:
    """Return the counted size: Python files exclude the lines of their import statements."""
    if not path.endswith((".py", ".pyi")):
        return len(content)
    try:
        tree = ast.parse(content)
    except (SyntaxError, ValueError):
        return len(content)
    lines = content.splitlines(keepends=True)
    imports = {
        number
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for number in range(node.lineno - 1, node.end_lineno or node.lineno)
    }
    # Subprocess tests embed Python source in multi-line strings; their imports count the same way.
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str) and node.end_lineno):
            continue
        if node.value.count("\n") != node.end_lineno - node.lineno or "import " not in node.value:
            continue
        try:
            embedded = ast.parse(textwrap.dedent(node.value))
        except SyntaxError:
            continue
        imports.update(
            node.lineno - 1 + number
            for inner in ast.walk(embedded)
            if isinstance(inner, (ast.Import, ast.ImportFrom))
            for number in range(inner.lineno - 1, inner.end_lineno or inner.lineno)
        )
    return len(content) - sum(len(lines[number]) for number in imports)


def tree_sizes(revision: str) -> dict[str, int]:
    """Return the counted size of every blob at a revision, or in the index when revision is `:`."""
    if revision != ":":
        entries = []
        for record in git("ls-tree", "-r", "-z", "--long", revision).split("\0")[:-1]:
            meta, path = record.split("\t", 1)
            _, kind, sha, size = meta.split()
            if kind == "blob":
                entries.append((sha, path, int(size)))
    else:
        records = [record.split("\t", 1) for record in git("ls-files", "-s", "-z").split("\0")[:-1]]
        shas = [(meta.split()[1], path) for meta, path in records if not meta.startswith("160000")]
        output = git("cat-file", "--batch-check=%(objectsize)", stdin="".join(f"{sha}\n" for sha, _ in shas))
        entries = [(sha, path, int(size)) for (sha, path), size in zip(shas, output.split(), strict=True)]
    sizes = {path: size for _, path, size in entries}
    # Only Python files over the cap can change status when imports are not counted.
    python = [(sha, path) for sha, path, size in entries if size > LIMIT_BYTES and path.endswith((".py", ".pyi"))]
    if python:
        batch = subprocess.run(["git", "cat-file", "--batch"], check=True, capture_output=True,
                               input="".join(f"{sha}\n" for sha, _ in python).encode()).stdout
        offset = 0
        for _, path in python:
            header_end = batch.index(b"\n", offset)
            length = int(batch[offset:header_end].split()[2])
            sizes[path] = measure(path, batch[header_end + 1:header_end + 1 + length])
            offset = header_end + 1 + length + 1
    return sizes


def changes(*diff_args: str) -> list[tuple[str | None, str | None]]:
    """Return (old path, new path) per change; a path is None when that side is absent."""
    fields = git("diff", "--name-status", "-z", "-M", *diff_args).split("\0")[:-1]
    result: list[tuple[str | None, str | None]] = []
    index = 0
    while index < len(fields):
        status = fields[index][0]
        if status in "RC":
            old, new = fields[index + 1], fields[index + 2]
            result.append((old if status == "R" else None, new))
            index += 3
            continue
        path = fields[index + 1]
        result.append((None if status == "A" else path, None if status == "D" else path))
        index += 2
    return result


def check(
    prior: dict[str, int] | None,
    current: dict[str, int],
    prior_policy: Callable[[str], bool] | None,
    entries: list[tuple[str | None, str | None]],
    sizes: dict[str, int],
) -> tuple[list[str], dict[str, int]]:
    """Return violations and the expected baseline for a tree."""
    sources = {new: old for old, new in entries if old is not None and new is not None}
    changed = {path for entry in entries for path in entry if path is not None}
    violations: list[str] = []
    expected: dict[str, int] = {}
    for path, size in sorted(sizes.items()):
        if size <= LIMIT_BYTES or not covered(path):
            continue
        source = sources.get(path, path)
        limit = prior.get(source) if prior is not None else current.get(path)
        if prior is not None and limit is not None:
            # CI honors a lower tip entry even when the file has since regrown.
            limit = min(limit, current.get(path, limit))
        if limit is None and prior_policy is not None and path not in changed and not prior_policy(source):
            limit = size
        if limit is None:
            violations.append(f"{path}: {size} bytes (~{size // 4} tokens) exceeds the cap of {LIMIT_BYTES} bytes")
        elif size > limit + SLACK_BYTES:
            violations.append(f"{path}: {size} bytes (~{size // 4} tokens) exceeds its baseline of {limit} bytes by more than {SLACK_BYTES}")
        elif prior is None and limit != size:
            violations.append(f"{BASELINE}: {path} is {limit}, expected {size}")
        else:
            expected[path] = min(size, limit)
    return violations, expected


def report(violations: list[str]) -> int:
    if not violations:
        return 0
    print(f"File size cap: {LIMIT_BYTES} bytes (5,000 tokens). Split these files or delete dead content;"
          " do not compress code or prose to fit:", file=sys.stderr)
    for violation in violations:
        print(f"  {violation}", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true", help="check the index (pre-commit)")
    mode.add_argument("--base", metavar="REF", help="check HEAD against REF (CI)")
    mode.add_argument("--write-baseline", action="store_true", help="record oversized files in the work tree")
    args = parser.parse_args()
    os.chdir(git("rev-parse", "--show-toplevel").strip())

    if args.write_baseline:
        paths = git("ls-files", "-z").split("\0")[:-1]
        write_baseline({p: s for p in paths if covered(p) and (s := measure(p, Path(p).read_bytes())) > LIMIT_BYTES})
        return 0

    if args.base:
        current = read_baseline("HEAD:")
        # Read the commit header so a shallow checkout is not mistaken for a root.
        if args.base == "HEAD^" and "\nparent " not in git("cat-file", "commit", "HEAD").partition("\n\n")[0]:
            prior, policy, entries = None, None, []
            current = current or {}
        else:
            verified = subprocess.run(["git", "rev-parse", "--verify", f"{args.base}^{{commit}}"])
            if verified.returncode:
                return verified.returncode
            prior = read_baseline(f"{args.base}:")
            if current is None:
                return report([f"{BASELINE}: deleted; it must stay once introduced"] if prior is not None else [])
            policy = read_policy(f"{args.base}:") if prior is not None else None
            entries = changes(args.base, "HEAD")
        violations, expected = check(prior, current, policy, entries, tree_sizes("HEAD"))
        if violations:
            return report(violations)
        for path in sorted(expected.keys() | current.keys()):
            if current.get(path) != expected.get(path):
                violations.append(f"{BASELINE}: {path} is {current.get(path)}, expected {expected.get(path)}"
                                  " (commit with the pre-commit hook to update it)")
        return report(violations)

    prior, staged = read_baseline("HEAD:"), read_baseline(":")
    if prior is None and staged is None:
        return 0
    # Derive staged entries from HEAD unless this commit introduces the baseline.
    policy = read_policy("HEAD:") if prior is not None else None
    violations, expected = check(prior, {} if prior is not None else staged or {}, policy,
                                 changes("--cached"), tree_sizes(":"))
    if violations:
        return report(violations)
    if expected != staged:
        write_baseline(expected)
        git("add", BASELINE)
        print(f"File size cap: updated {BASELINE}.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
