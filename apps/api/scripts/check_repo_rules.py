"""Repository rules that a machine holds. One function per rule; standard library only.

--staged (pre-commit) checks the staged files and the staged diff against HEAD.
--base REF (CI, pre-push) checks the committed files, the diff from REF to HEAD and the
commit messages after REF. --no-messages leaves the messages out: a push run on main
cannot repair a message. --commit-msg FILE (commit-msg hook) checks one message.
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
HEADER = re.compile(r"Status: \w+ \| Last verified: (\d{4}-\d{2}-\d{2})")
COMMENT = r"(?:#|//|/\*|^\s*\*|--|<!--)"
MARKER = re.compile(COMMENT + r".*?\b(TODO|FIXME)\b")
TRACKED_WORK = re.compile(r"#\d+|\b(?:WS|W|L)\d+[a-z]?\b")
SUPPRESSION = re.compile(r"(?i)#\s*(?:noqa|type:\s*ignore|pyright:\s*ignore)\b"
                         r"(?P<code>:\s*[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*|\[[\w, -]+\])?")
FOREIGN_MANIFEST = re.compile(r"(requirements[^/]*\.txt|Pipfile(\.lock)?|poetry\.lock|pnpm-lock\.yaml|yarn\.lock|bun\.lockb?)")
PIP_INSTALL = re.compile(r"(?<!uv )\bpip3? install\b([^&;|]*)")
FOREIGN_INSTALL = re.compile(r"\b(?:pnpm|yarn|bun|poetry|pipenv)\s+(?:install|add)\b")
RECIPE = re.compile(r"(Dockerfile[^/]*|Makefile[^/]*|[^/]+\.(sh|yml|yaml|mk))")
STATUS_DOC = re.compile(r"(?i)(^|[-_.])hand(off|over)([-_.]|$)|(^|[-_])status\.md$|(status|progress)[-_.]?report"
                        r"|\d{4}-\d{2}-\d{2}.*(status|progress)")
RAW_CONTROL = re.compile(r"(?<!['\"`])<(button|input|select|textarea)(?=[\s>/]|$)")
COMMENT_LINE = re.compile(r"\s*(?://|/?\*|\{/\*)")
URL = re.compile(r"\w+://\S+")
DOC_REFERENCE = re.compile(r"([\w./-]+\.md)(?:\s*§+\s*`?(\d+(?:\.\d+)*|[\w-]+)|#([a-z0-9_-]+))")
CANON_PATH = re.compile(r"(?<![\w./-])((?:\.\./)*(?:(?:spec|architecture|DESIGN)\.md|architecture/[\w-]+\.md))")
DOC_LINK = re.compile(r"\]\(([^)\s#]+\.md)(?:#[^)\s]*)?\)")
AI_NAME = r"(?:claude(?: code)?|codex|chatgpt|(?:github )?copilot|cursor(?: agent)?|gemini|devin|opencode|aider)"
AI_ADDRESS = (r"(?:noreply@anthropic\.com|@openai\.com|cursoragent@cursor\.com|copilot@users\.noreply\.github\.com"
              r"|devin-ai-integration|google-labs-jules|gemini-code-assist"
              r"|(?:claude|codex|chatgpt|copilot|cursor|gemini|devin)[\w-]*\[bot\]@users\.noreply\.github\.com)")
AI_TRAILER = re.compile(
    r"(?im)^\s*(?:claude-session\s*:"
    rf"|(?:\S+\s)?generated with\s+\[?(?:openai\s+)?{AI_NAME}\b"
    rf"|(?:co-authored-by|assisted-by|signed-off-by)\s*:\s*(?:{AI_NAME}(?:\s+(?:opus|sonnet|haiku|fable|mythos))?"
    rf"[\s\d.]*(?:<|$)|.*<[^>]*{AI_ADDRESS}))"
)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


class Tree:
    """The files of the checked revision: the index for --staged, HEAD for --base."""

    def __init__(self, staged: bool) -> None:
        self.revision = ":" if staged else "HEAD:"
        listing = git("ls-files", "-s", "-z") if staged else git("ls-tree", "-r", "-z", "HEAD")
        entries = [entry.split("\t", 1) for entry in listing.split("\0")[:-1]]
        self.links = {path for meta, path in entries if meta.startswith("120000")}
        self.paths = [path for _meta, path in entries]
        # A work-tree file that differs from the revision is read from Git, not from disk.
        self.differs = set(git("diff", "--name-only", "-z", *([] if staged else ["HEAD"])).split("\0"))

    def read(self, path: str) -> str | None:
        """The text of a regular file; a link, a binary or a missing file reads as None."""
        if path in self.links:
            return None
        try:
            return self.target(path) if path in self.differs else Path(path).read_text()
        except (OSError, UnicodeDecodeError, subprocess.CalledProcessError):
            return None

    def target(self, path: str) -> str:
        return git("show", self.revision + path)

    def lines(self, paths, tokens: tuple[str, ...], suffixes: frozenset[str] = SOURCE_SUFFIXES):
        """Lines that hold a token. Each caller's pattern needs one, and a substring test costs far less."""
        for path in paths:
            if PurePosixPath(path).suffix not in suffixes or path in SELF or path.startswith(EXEMPT) \
                    or "/fixtures/" in path:
                continue
            text = self.read(path) or ""
            if not any(token in text for token in tokens):
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if any(token in line for token in tokens):
                    yield path, number, line


def agent_file_link(tree: Tree) -> list[str]:
    if "AGENTS.md" not in tree.paths:
        return []
    if "CLAUDE.md" in tree.links and tree.target("CLAUDE.md") == "AGENTS.md":
        return []
    return ["CLAUDE.md: must be a symlink to AGENTS.md; edit AGENTS.md only"]


def markers_name_a_reference(tree: Tree) -> list[str]:
    return [f"{path}:{number}: name an issue (#123), a roadmap slice (WS4 slice 2) or a lock (L123) on the {match[1]} line"
            for path, number, line in tree.lines(tree.paths, ("TODO", "FIXME"))
            if (match := MARKER.search(line)) and not TRACKED_WORK.search(line)]


def suppressions_name_a_rule(tree: Tree) -> list[str]:
    return [f"{path}:{number}: name the suppressed rule (noqa: F401, type: ignore[arg-type])"
            for path, number, line in tree.lines([path for path in tree.paths if path.endswith((".py", ".pyi"))], ("#",))
            for match in SUPPRESSION.finditer(line) if not match["code"]]


def toolchain(tree: Tree) -> list[str]:
    found = [f"{path}: dependencies go through uv (pyproject.toml, uv.lock) and npm in apps/app (package-lock.json)"
             for path in tree.paths if FOREIGN_MANIFEST.fullmatch(PurePosixPath(path).name) and "/fixtures/" not in path]
    for path in tree.paths:
        if not RECIPE.fullmatch(PurePosixPath(path).name) or path.startswith(EXEMPT):
            continue
        for number, line in enumerate((tree.read(path) or "").splitlines(), 1):
            # pip may install only uv (and itself); every other Python package goes through uv.
            packages = [re.split(r"[=<>~!\[]", word.strip("'\""))[0] for match in PIP_INSTALL.finditer(line)
                        for word in match[1].split() if not word.startswith("-") and word != "\\" and "://" not in word]
            if any(package not in ("pip", "uv") for package in packages) or (PIP_INSTALL.search(line) and not packages):
                found.append(f"{path}:{number}: install Python packages with uv, not pip")
            if FOREIGN_INSTALL.search(line):
                found.append(f"{path}:{number}: install with uv (Python) or npm in apps/app (JavaScript)")
    return found


def no_status_documents(tree: Tree) -> list[str]:
    return [f"{path}: no status or handoff files; current state lives in the canon docs and the commit history"
            for path in tree.paths if path.endswith(".md") and STATUS_DOC.search(PurePosixPath(path).name)]


def shared_controls(tree: Tree) -> list[str]:
    return [f"{path}:{number}: use the primitive from apps/app/components/ui, not a raw <{match[1]}>"
            for path in tree.paths
            if path.endswith((".tsx", ".jsx")) and path.startswith(("apps/app/app/", "apps/app/components/", "apps/app/lib/"))
            and not path.startswith("apps/app/components/ui/")
            for number, line in enumerate((tree.read(path) or "").splitlines(), 1)
            if not COMMENT_LINE.match(line) and (match := RAW_CONTROL.search(line))]


def headings(text: str) -> list[tuple[str, bool]]:
    """Each heading outside a code fence, lower case, with whether text follows before its next peer."""
    found: list[list] = []
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        match = None if fenced else re.match(r"(#{1,6})\s+(.+)", line)
        for entry in found:
            entry[3] = entry[3] or (match is not None and len(match[1]) <= entry[0])
            entry[2] = entry[2] or (not entry[3] and bool(line.strip()))
        if match:
            found.append([len(match[1]), match[2].replace("`", "").strip().lower(), False, False])
    return [(title, body) for _level, title, body, _closed in found]


def document_references(tree: Tree) -> list[str]:
    """A reference to a tracked document, or to a section of one, names a file and a heading that exist."""
    docs = {path for path in tree.paths if path.endswith(".md")}
    by_name: dict[str, list[str]] = {}
    for path in docs:
        by_name.setdefault(PurePosixPath(path).name, []).append(path)
    cache: dict[str, list[tuple[str, bool]]] = {}

    def resolve(source: str, name: str) -> list[str]:
        beside = os.path.normpath(os.path.join(os.path.dirname(source), name))
        rooted = os.path.normpath(name.lstrip("/"))
        return [path for path in (beside, rooted) if path in docs][:1] or ([] if "/" in name else by_name.get(name, []))

    found = []
    readers = [path for path in docs if PurePosixPath(path).name != "CHANGELOG.md"]
    for path, number, line in [*tree.lines(tree.paths, (".md",)),
                               *tree.lines(readers, (".md",), suffixes=frozenset({".md"}))]:
        line = URL.sub("", line)
        for link in DOC_LINK.finditer(line) if path.endswith(".md") else ():
            if not resolve(path, link[1]):
                found.append(f"{path}:{number}: the link target {link[1]} is not a tracked document")
        for canon in CANON_PATH.finditer(line):
            if not resolve(path, canon[1]):
                found.append(f"{path}:{number}: {canon[1]} is not a tracked document")
        for match in DOC_REFERENCE.finditer(line):
            targets, word, anchor = resolve(path, match[1]), (match[2] or "").lower().replace("-", " "), match[3]
            if not targets:
                continue
            titles = [entry for target in targets
                      for entry in cache.setdefault(target, headings(tree.read(target) or ""))]
            if anchor:
                held = [body for title, body in titles if re.sub(r"[^\w\- ]", "", title).replace(" ", "-") == anchor]
            elif word[0].isdigit():
                held = [body for title, body in titles if title.startswith((f"{word}.", f"{word} "))]
            else:
                held = [body for title, body in titles
                        if re.sub(r"^[\d.]+\s*", "", title).replace("-", " ").startswith(word)]
            if not held:
                found.append(f"{path}:{number}: {match[1]} has no section for this reference: {match[0].strip()}")
            elif not any(held):
                found.append(f"{path}:{number}: the section is empty: {match[0].strip()}")
    return found


def canon_header_form(tree: Tree) -> list[str]:
    """Lines 1 to 5 of a canon doc hold one status line with the date and nothing after it."""
    return [f"{path}: lines 1 to 5 need one line of the form 'Status: canonical | Last verified: YYYY-MM-DD'"
            for path in tree.paths if CANON_DOCS.fullmatch(path)
            if sum(bool(HEADER.fullmatch(line.strip())) for line in (tree.read(path) or "").splitlines()[:5]) != 1]


TREE_RULES = (agent_file_link, markers_name_a_reference, suppressions_name_a_rule, toolchain, no_status_documents,
              shared_controls, document_references, canon_header_form)


def canon_dates(tree: Tree, changed: list[str], floor_for) -> list[str]:
    """A changed canon doc carries a real Last verified date, no older than the change and not after tomorrow."""
    found = []
    for path in changed:
        match = HEADER.search("\n".join((tree.read(path) or "").splitlines()[:5])) if CANON_DOCS.fullmatch(path) else None
        if not match:
            continue
        try:
            verified = date.fromisoformat(match[1])
        except ValueError:
            found.append(f"{path}: the Last verified date {match[1]} is not a calendar date")
            continue
        floor = floor_for(path)
        if floor and verified < floor:
            found.append(f"{path}: bump the Last verified date in its header (it is {match[1]}; the change is newer)")
        elif verified > date.today() + timedelta(days=1):
            found.append(f"{path}: the Last verified date {match[1]} is in the future")
    return found


def suppression_reasons(diff: str) -> list[str]:
    """An added suppression gives its reason in the same comment."""
    found, path = [], ""
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:]
        elif line.startswith("+") and path.endswith((".py", ".pyi")) and path not in SELF \
                and (match := SUPPRESSION.search(line)):
            if not re.search(r"[A-Za-z]{3,}", SUPPRESSION.sub("", line[match.start():])):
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
    mode.add_argument("--staged", action="store_true", help="check the staged files and the staged diff (pre-commit)")
    mode.add_argument("--base", metavar="REF", help="check HEAD against REF (CI, pre-push)")
    mode.add_argument("--commit-msg", metavar="FILE", help="check one commit message (commit-msg hook)")
    parser.add_argument("--no-messages", action="store_true", help="with --base: skip the commit messages")
    args = parser.parse_args()
    if args.commit_msg:
        lines = Path(args.commit_msg).read_text().splitlines()
        return report(message_trailers("\n".join(line for line in lines if not line.startswith("#")), "commit message"))

    os.chdir(git("rev-parse", "--show-toplevel").strip())
    tree = Tree(staged=args.staged)
    violations = [violation for rule in TREE_RULES for violation in rule(tree)]
    # The local date can be a day ahead of the date on a CI runner.
    yesterday = date.today() - timedelta(days=1)
    if args.staged:
        changed = git("diff", "--cached", "--name-only", "--diff-filter=AM", "-z").split("\0")[:-1]
        violations += canon_dates(tree, changed, lambda path: yesterday)
        violations += suppression_reasons(git("diff", "--cached", "-M", "--unified=0", "--diff-filter=AMR"))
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
    violations += canon_dates(tree, changed, change_date)
    violations += suppression_reasons(git("diff", "-M", "--unified=0", "--diff-filter=AMR", args.base, "HEAD"))
    for record in () if args.no_messages else git("log", "--format=%h%x00%B%x01", span).split("\x01"):
        sha, _, message = record.strip().partition("\0")
        violations += message_trailers(message, f"commit {sha}") if sha else []
    return report(violations)


if __name__ == "__main__":
    raise SystemExit(main())
