#!/usr/bin/env python
"""Pack-build check for source_html_v1 materials; writes the source_checked_sha256 stamp.

Contract: architecture/source-html-v1.md § Pack-build checks. Usage::

    uv run python apps/api/scripts/check_source_html.py <materials-directory-or-file>...

Every ``<file>.metadata.yaml`` with ``content_mode: source_html_v1`` under the
given paths names one source. The static checks run first. A source that passes
them and has no script or SVG animation is stamped without a browser load: the
static checks are its whole check. Any other source loads in headless Chromium through
``apps/app/scripts/check-source-html.mjs`` (run ``npm ci`` and
``npx playwright install chromium`` in ``apps/app`` first), once with each initial theme. A request, WebSocket or navigation refuses it with
``source_network``; an uncaught error, or a check that does not finish in time,
refuses it with ``source_script_error``. The browser receives the bytes the
static checks read, and a source that passes gets ``source_checked_sha256`` (the
hash of those bytes) only when the file still holds them. A source that fails
loses any stamp; when the browser run fails, every source in the run does. The
script prints one JSON result per source and exits 1 when any source fails.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

import yaml

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
APP_ROOT = API_ROOT.parent / "app"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.content.candidate_workspace_identity import workspace_content_hash
from app.content.source_html_rules import STAMP_KEY, SourceHTMLValidationError
from app.core.source_html import static_source_stamp

METADATA_SUFFIX = ".metadata.yaml"
BROWSER_SCRIPT = APP_ROOT / "scripts" / "check-source-html.mjs"
# One browser for every source: start-up, then two loads of about one second per
# source, or the browser script's 15-second deadline per load and a browser
# restart when a source hangs.
BROWSER_TIMEOUT_SECONDS = 30
BROWSER_TIMEOUT_SECONDS_PER_SOURCE = 40
_STAMP_LINE = re.compile(rf"^{STAMP_KEY}:.*(?:\n|$)", re.MULTILINE)

# Takes (path, content) pairs; returns one {path, network, errors} report per pair.
BrowserCheck = Callable[[list[tuple[Path, str]]], list[dict[str, Any]]]


def find_sources(paths: Iterable[Path]) -> list[tuple[Path, Path]]:
    """(content, metadata) pairs of the source_html_v1 materials under the paths."""
    metadata_paths: list[Path] = []
    for path in paths:
        if path.is_dir():
            metadata_paths.extend(sorted(path.rglob(f"*{METADATA_SUFFIX}")))
        elif path.is_file():
            metadata_paths.append(path.with_name(path.name + METADATA_SUFFIX))
        else:
            raise ValueError(f"path not found: {path}")
    sources = []
    for metadata_path in metadata_paths:
        if not metadata_path.is_file():
            raise ValueError(f"material metadata missing: {metadata_path}")
        metadata = yaml.safe_load(metadata_path.read_text(encoding="utf-8"))
        if isinstance(metadata, dict) and metadata.get("content_mode") == "source_html_v1":
            sources.append((metadata_path.with_name(metadata_path.name.removesuffix(METADATA_SUFFIX)), metadata_path))
    if not sources:
        raise ValueError("no source_html_v1 materials found")
    return sources


def run_browser(sources: list[tuple[Path, str]]) -> list[dict[str, Any]]:
    """The headless check of these contents: one {path, network, errors} report per source, in order."""
    node = shutil.which("node")
    if node is None or not (APP_ROOT / "node_modules" / "@playwright" / "test").is_dir():
        raise RuntimeError("the headless check needs node and apps/app dependencies: run npm ci in apps/app")
    completed = subprocess.run(
        [node, str(BROWSER_SCRIPT)], cwd=APP_ROOT, capture_output=True, text=True, check=False,
        input=json.dumps([{"path": str(path), "content": content} for path, content in sources]),
        timeout=BROWSER_TIMEOUT_SECONDS + BROWSER_TIMEOUT_SECONDS_PER_SOURCE * len(sources),
    )
    if completed.returncode != 0:
        raise RuntimeError(f"headless check failed (exit {completed.returncode}): {completed.stderr.strip()[-2000:]}")
    reports = json.loads(completed.stdout)
    if [report["path"] for report in reports] != [str(path) for path, _ in sources]:
        raise RuntimeError("headless check returned reports for other files")
    return reports


def write_stamp(metadata_path: Path, stamp: str | None) -> None:
    """Set or remove the top-level stamp line; every other line stays as written."""
    text = _STAMP_LINE.sub("", metadata_path.read_text(encoding="utf-8"))
    if stamp is not None:
        if text and not text.endswith("\n"):
            text += "\n"
        text += f"{STAMP_KEY}: {stamp}\n"
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError:
        loaded = None
    if not isinstance(loaded, dict) or loaded.get(STAMP_KEY) != stamp:
        raise ValueError(f"cannot write {STAMP_KEY} as a top-level key: {metadata_path}")
    # A sibling file replaces the metadata in one step, so a failed write leaves it whole.
    temporary = metadata_path.with_name(f".{metadata_path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        if yaml.safe_load(temporary.read_text(encoding="utf-8")).get(STAMP_KEY) != stamp:
            raise ValueError(f"the stamp did not read back: {metadata_path}")
        os.replace(temporary, metadata_path)
    finally:
        temporary.unlink(missing_ok=True)


def check_sources(paths: Iterable[Path], *, browser: BrowserCheck = run_browser) -> list[dict[str, Any]]:
    """Check every source under the paths and stamp or unstamp its metadata."""
    entries: list[tuple[Path, Path, bytes, dict[str, Any]]] = []
    checked: list[tuple[Path, str]] = []
    for content_path, metadata_path in find_sources(paths):
        raw = content_path.read_bytes()
        content = raw.decode("utf-8")
        result: dict[str, Any] = {"path": str(content_path), "hash": workspace_content_hash(content),
                                  "rule": None, "detail": []}
        try:
            if static_source_stamp(content) is None:
                checked.append((content_path, content))
        except SourceHTMLValidationError as exc:
            result.update(rule=exc.rule, detail=[exc.detail] if exc.detail else [])
        entries.append((content_path, metadata_path, raw, result))
    try:
        reports = browser(checked) if checked else []
    except Exception:
        # No source in an aborted run keeps a stamp: none of them passed this check.
        for _, metadata_path, _, _ in entries:
            write_stamp(metadata_path, None)
        raise
    by_path = {Path(report["path"]): report for report in reports}
    for content_path, metadata_path, raw, result in entries:
        report = by_path.get(content_path)
        if report is not None and report["network"]:
            result.update(rule="source_network", detail=report["network"])
        elif report is not None and report["errors"]:
            result.update(rule="source_script_error", detail=report["errors"])
        stamp = None
        if result["rule"] is None:
            if content_path.read_bytes() == raw:
                stamp = result["hash"]
            else:
                result["detail"] = ["the file changed during the check; run the check again"]
        write_stamp(metadata_path, stamp)
        result["passed"] = stamp is not None
    return [result for _, _, _, result in entries]


def main() -> int:
    parser = argparse.ArgumentParser(description="Check source_html_v1 materials and write source_checked_sha256.")
    parser.add_argument("paths", nargs="+", type=Path, help="Materials directories or source files")
    args = parser.parse_args()
    try:
        results = check_sources(args.paths)
    except (RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"check-source-html failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(results, indent=2))
    return 0 if all(result["passed"] for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
