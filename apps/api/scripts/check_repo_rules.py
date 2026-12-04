"""Repository rules that a machine holds. One function per rule; standard library only.

--staged (pre-commit) checks the work tree and the staged diff against HEAD.
--base REF (CI, pre-push) checks the work tree, the diff from REF to HEAD and the
commit messages after REF. --commit-msg FILE (commit-msg hook) checks one message.
"""

from __future__ import annotations

import argparse
from datetime import date, timedelta
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys


SCRIPT = "apps/api/scripts/check_repo_rules.py"
# This script and its test spell the patterns they look for.
SELF = frozenset({SCRIPT, "apps/api/tests/test_check_repo_rules_script.py"})
SOURCE_SUFFIXES = frozenset({".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".css", ".sh", ".sql",
                             ".yml", ".yaml", ".toml", ".tf"})
# Vendored or frozen content keeps the text it arrived with.
EXEMPT = ("apps/app/public/", "examples/")
CANON_DOCS = re.compile(r"(spec|architecture|DESIGN)\.md|architecture/[^/]+\.md")
VERIFIED = re.compile(r"Last verified:\s*(\d{4}-\d{2}-\d{2})")
HEADER_LIMIT = 120
# The browser validator repeats the server validator file for file; both must give the same verdict.
MIRROR_ROOTS = ("apps/api/app/core/", "apps/app/lib/aiw/output-html/")
MIRRORS = {"output_html_styles.py": "css-styles.ts", "output_html_declarations.py": "css-declarations.ts",
           "output_html_allowlist.py": "css-allowlist.ts", "output_html_elements.py": "elements.ts",
           "output_html_operations.py": "operations.ts", "output_html_text.py": "text.ts",
           "css_lexer.py": "css-lexer.ts", "output_html.py": "sanitize.ts"}
MARKER = re.compile(r"\b(TODO|FIXME)\b(?!\([^)\s][^)]*\))")
ISSUE = re.compile(r"#\d+")
SUPPRESSION = re.compile(r"#\s*(?:noqa|type:\s*ignore)\b(?P<code>:\s*[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*|\[[a-z0-9_, -]+\])?")
FOREIGN_MANIFEST = re.compile(r"(requirements[^/]*\.txt|Pipfile(\.lock)?|poetry\.lock|pnpm-lock\.yaml|yarn\.lock|bun\.lockb?)")
PIP_INSTALL = re.compile(r"\bpip3? install\b(?!(?: --?[\w-]+)* uv\b)")
RECIPE = re.compile(r"(Dockerfile[^/]*|Makefile[^/]*|[^/]+\.(sh|yml|yaml|mk))")
STATUS_DOC = re.compile(r"(?i)(^|[-_.])(handoff|status)([-_.]|$)")
RAW_CONTROL = re.compile(r"<(button|input|select|textarea)\b")
DOC_REFERENCE = re.compile(r"([\w./-]+\.md)(?:\s*§+\s*`?([\w.]+)|#([a-z0-9_-]+))")
HEADING = re.compile(r"(?m)^#{1,6}\s+(.+)$")
AI_TRAILER = re.compile(
    r"(?im)^\s*(?:claude-session\s*:|(?:\S+\s)?generated with\b"
    r"|co-authored-by\s*:.*\b(?:claude|anthropic|codex|openai|chatgpt|copilot|cursor|gemini|devin)\b)"
)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def read(path: str) -> str | None:
    try:
        return Path(path).read_text()
    except (FileNotFoundError, IsADirectoryError, UnicodeDecodeError):
        return None


def source_lines(paths: list[str], suffixes: frozenset[str] = SOURCE_SUFFIXES):
    for path in paths:
        if PurePosixPath(path).suffix not in suffixes or path in SELF or path.startswith(EXEMPT) \
                or "/fixtures/" in path:
            continue
        for number, line in enumerate((read(path) or "").splitlines(), 1):
            yield path, number, line


def agent_file_link(paths: list[str]) -> list[str]:
    if "AGENTS.md" not in paths:
        return []
    if os.path.islink("CLAUDE.md") and os.readlink("CLAUDE.md") == "AGENTS.md":
        return []
    return ["CLAUDE.md: must be a symlink to AGENTS.md; edit AGENTS.md only"]


def markers_name_a_reference(paths: list[str]) -> list[str]:
    return [f"{path}:{number}: name an issue (#123) or a roadmap slice: {match[1]}(<reference>)"
            for path, number, line in source_lines(paths)
            if (match := MARKER.search(line)) and not ISSUE.search(line)]


def suppressions_name_a_rule(paths: list[str]) -> list[str]:
    return [f"{path}:{number}: name the suppressed rule (noqa: F401, type: ignore[arg-type])"
            for path, number, line in source_lines(paths) if path.endswith((".py", ".pyi"))
            for match in SUPPRESSION.finditer(line) if not match["code"]]


def toolchain(paths: list[str]) -> list[str]:
    found = [f"{path}: dependencies go through uv (pyproject.toml, uv.lock) and npm in apps/app (package-lock.json)"
             for path in paths if FOREIGN_MANIFEST.fullmatch(PurePosixPath(path).name) and "/fixtures/" not in path]
    for path in paths:
        if RECIPE.fullmatch(PurePosixPath(path).name) and not path.startswith(EXEMPT):
            found += [f"{path}:{number}: install Python packages with uv, not pip"
                      for number, line in enumerate((read(path) or "").splitlines(), 1) if PIP_INSTALL.search(line)]
    return found


def canon_header_is_short(paths: list[str]) -> list[str]:
    """The header of a canon doc holds the date; the history of changes lives in the commit log."""
    return [f"{path}: keep the Last verified line to the date ({len(line)} characters; the limit is {HEADER_LIMIT})"
            for path in paths if CANON_DOCS.fullmatch(path)
            for line in (read(path) or "").splitlines()[:5] if VERIFIED.search(line) and len(line) > HEADER_LIMIT]


def no_status_documents(paths: list[str]) -> list[str]:
    return [f"{path}: no status or handoff files; current state lives in the canon docs and the commit history"
            for path in paths if path.endswith(".md") and STATUS_DOC.search(PurePosixPath(path).name)]


def shared_controls(paths: list[str]) -> list[str]:
    return [f"{path}:{number}: use the primitive from apps/app/components/ui, not a raw <{match[1]}>"
            for path in paths
            if path.endswith(".tsx") and path.startswith(("apps/app/app/", "apps/app/components/"))
            and not path.startswith("apps/app/components/ui/")
            for number, line in enumerate((read(path) or "").splitlines(), 1) if (match := RAW_CONTROL.search(line))]


def document_references(paths: list[str]) -> list[str]:
    """A reference to a section of a tracked document names a heading that the document has."""
    documents: dict[str, list[str]] = {}
    for path in paths:
        if path.endswith(".md"):
            documents.setdefault(PurePosixPath(path).name, []).append(path)
    titles = {name: [title.replace("`", "").strip().lower() for path in group for title in HEADING.findall(read(path) or "")]
              for name, group in documents.items()}
    found = []
    readers = [path for path in paths if path.endswith(".md") and PurePosixPath(path).name != "CHANGELOG.md"]
    for path, number, line in [*source_lines(paths), *source_lines(readers, suffixes=frozenset({".md"}))]:
        for match in DOC_REFERENCE.finditer(line):
            name, word, anchor = PurePosixPath(match[1]).name, (match[2] or "").strip(".").lower(), match[3]
            if name not in titles or not (word or anchor):
                continue
            if anchor:
                held = any(re.sub(r"[^\w\- ]", "", title).replace(" ", "-") == anchor for title in titles[name])
            else:
                held = any(title.startswith(f"{word}.") if word.isdigit() else re.sub(r"^\d+\.\s*", "", title).startswith(word)
                           for title in titles[name])
            if not held:
                found.append(f"{path}:{number}: {name} has no section for this reference: {match[0].strip()}")
    return found


TREE_RULES = (agent_file_link, markers_name_a_reference, suppressions_name_a_rule, toolchain, no_status_documents,
              shared_controls, document_references, canon_header_is_short)


def canon_headers(changed: list[str], floor_for) -> list[str]:
    """A changed canon doc carries a Last verified date no older than the change."""
    found = []
    for path in changed:
        text = read(path) if CANON_DOCS.fullmatch(path) else None
        match = VERIFIED.search("\n".join(text.splitlines()[:5])) if text else None
        floor = floor_for(path) if match else None
        if match and floor and date.fromisoformat(match[1]) < floor:
            found.append(f"{path}: bump the Last verified date in its header (it is {match[1]}; the change is newer)")
    return found


def mirrored_files(changed: list[str]) -> list[str]:
    """A change to one output validator file comes with a change to its mirror in the other language."""
    found = []
    for server, browser in MIRRORS.items():
        pair = (MIRROR_ROOTS[0] + server, MIRROR_ROOTS[1] + browser)
        touched = [path in changed for path in pair]
        if any(touched) and not all(touched):
            here, there = pair if touched[0] else pair[::-1]
            found.append(f"{here}: its mirror {there} did not change; the two validators must give the same verdict")
    return found


def suppression_reasons(diff: str) -> list[str]:
    """An added suppression gives its reason on the same line."""
    found, path = [], ""
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:]
        elif line.startswith("+") and path.endswith((".py", ".pyi")) and path not in SELF and SUPPRESSION.search(line):
            comment = line[1:].partition("#")[2]
            if not re.search(r"[A-Za-z]{3,}", SUPPRESSION.sub("", "#" + comment)):
                found.append(f"{path}: give the reason on the same line: {line[1:].strip()}")
    return found


def message_trailers(message: str, label: str) -> list[str]:
    return [f"{label}: remove the AI attribution or session line: {match[0].strip()}"
            for match in AI_TRAILER.finditer(message)]


def report(violations: list[str]) -> int:
    if violations:
        print("Repository rules:", file=sys.stderr)
        for violation in violations:
            print(f"  {violation}", file=sys.stderr)
    return 1 if violations else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true", help="check the work tree and the staged diff (pre-commit)")
    mode.add_argument("--base", metavar="REF", help="check HEAD against REF (CI, pre-push)")
    mode.add_argument("--commit-msg", metavar="FILE", help="check one commit message (commit-msg hook)")
    args = parser.parse_args()
    if args.commit_msg:
        lines = Path(args.commit_msg).read_text().splitlines()
        return report(message_trailers("\n".join(line for line in lines if not line.startswith("#")), "commit message"))

    os.chdir(git("rev-parse", "--show-toplevel").strip())
    paths = git("ls-files", "-z").split("\0")[:-1]
    violations = [violation for rule in TREE_RULES for violation in rule(paths)]
    yesterday = date.today() - timedelta(days=1)
    if args.staged:
        changed = git("diff", "--cached", "--name-only", "--diff-filter=AM", "-z").split("\0")[:-1]
        violations += canon_headers(changed, lambda path: yesterday) + mirrored_files(changed)
        violations += suppression_reasons(git("diff", "--cached", "--unified=0", "--diff-filter=AM"))
        return report(violations)

    # A root commit has no earlier revision: the tree rules still apply.
    if args.base == "HEAD^" and "\nparent " not in git("cat-file", "commit", "HEAD").partition("\n\n")[0]:
        return report(violations)
    verified = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{args.base}^{{commit}}"],
                              capture_output=True)
    if verified.returncode:
        print(f"Repository rules: {args.base} is not a commit in this checkout", file=sys.stderr)
        return verified.returncode
    span = f"{args.base}..HEAD"

    def change_date(path: str) -> date | None:
        stamp = git("log", "-1", "--format=%ad", "--date=short", span, "--", path).strip()
        return date.fromisoformat(stamp) - timedelta(days=1) if stamp else None

    changed = git("diff", "--name-only", "--diff-filter=AM", "-z", args.base, "HEAD").split("\0")[:-1]
    violations += canon_headers(changed, change_date) + mirrored_files(changed)
    violations += suppression_reasons(git("diff", "--unified=0", "--diff-filter=AM", args.base, "HEAD"))
    for record in git("log", "--format=%h%x00%B%x01", span).split("\x01"):
        sha, _, message = record.strip().partition("\0")
        violations += message_trailers(message, f"commit {sha}") if sha else []
    return report(violations)


if __name__ == "__main__":
    raise SystemExit(main())
