"""Build credential-screened Markdown and JSON indexes for a QA evidence directory."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[3]
GENERATED_INDEX_NAMES = {"index.json", "index.md"}
PASS_FAIL_PATTERN = re.compile(r"\b(PASS|FAIL)\b")
# Only standalone evidence metadata is exempt from the hex-token heuristic.
# Bearer and JWT checks always inspect the original content.
EVIDENCE_HASH_PATTERN = re.compile(
    rb"(?im)^[ \t]*(?:-[ \t]+)?(?:Commit:[ \t]+`?[0-9a-f]{40}`?"
    rb"|content_sha256:[ \t]+`?[0-9a-f]{64}`?)[ \t]*\r?$"
)
SECRET_PATTERNS = (
    (
        "bearer token",
        re.compile(rb"(?i)\bbearer[ \t]+[A-Za-z0-9._~+/=-]{8,}"),
    ),
    (
        "JWT",
        re.compile(
            rb"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\."
            rb"[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_-])"
        ),
    ),
    (
        "hex token",
        re.compile(rb"(?<![0-9A-Fa-f])[0-9A-Fa-f]{32,}(?![0-9A-Fa-f])"),
    ),
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence_dir", type=Path, help="QA evidence directory to index")
    parser.add_argument("--tester", required=True, help="Tester name or identifier")
    parser.add_argument("--environment", required=True, help="QA environment label")
    parser.add_argument(
        "--charter",
        help="Charter name; defaults to the evidence directory name",
    )
    return parser


def _git_commit_sha() -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _build_date() -> date:
    return date.today()


def _evidence_files(evidence_dir: Path) -> list[Path]:
    return sorted(
        (
            path
            for path in evidence_dir.rglob("*")
            if path.is_file()
            and not (
                path.parent == evidence_dir and path.name in GENERATED_INDEX_NAMES
            )
        ),
        key=lambda path: path.relative_to(evidence_dir).as_posix(),
    )


def _secret_kinds(content: bytes) -> list[str]:
    return [
        name for name, pattern in SECRET_PATTERNS
        if pattern.search(
            EVIDENCE_HASH_PATTERN.sub(b"", content) if name == "hex token" else content
        )
    ]


def _scan_for_secrets(evidence_dir: Path, files: list[Path]) -> list[tuple[str, list[str]]]:
    findings = []
    for path in files:
        kinds = _secret_kinds(path.read_bytes())
        if kinds:
            findings.append((path.relative_to(evidence_dir).as_posix(), kinds))
    return findings


def _file_records(evidence_dir: Path, files: list[Path]) -> list[dict[str, Any]]:
    records = []
    for path in files:
        records.append(
            {
                "path": path.relative_to(evidence_dir).as_posix(),
                "size_bytes": path.stat().st_size,
            }
        )
    return records


def _note_results(evidence_dir: Path) -> list[dict[str, Any]]:
    notes_path = evidence_dir / "notes.md"
    if not notes_path.is_file():
        return []
    results = []
    for line_number, line in enumerate(
        notes_path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        match = PASS_FAIL_PATTERN.search(line)
        if match:
            results.append(
                {
                    "line": line_number,
                    "status": match.group(1),
                    "text": line,
                }
            )
    return results


def _markdown(payload: dict[str, Any]) -> str:
    lines = [
        f"# QA evidence index: {payload['run_name']}",
        "",
        f"- Charter: {payload['charter']}",
        f"- Commit: `{payload['commit_sha']}`",
        f"- Date: {payload['date']}",
        f"- Tester: {payload['tester']}",
        f"- Environment: {payload['environment']}",
        "",
        "## Results extracted from notes.md",
        "",
    ]
    if payload["results"]:
        for result in payload["results"]:
            lines.append(
                f"- {result['status']} (notes.md:{result['line']}): {result['text']}"
            )
    else:
        lines.append("No PASS/FAIL lines found.")
    lines.extend(
        [
            "",
            "## Files",
            "",
            "| Path | Size (bytes) |",
            "| --- | ---: |",
        ]
    )
    for record in payload["files"]:
        lines.append(f"| `{record['path']}` | {record['size_bytes']} |")
    lines.extend(["", "SECRETS SCAN: PASS", ""])
    return "\n".join(lines)


def _build_payload(
    evidence_dir: Path,
    *,
    tester: str,
    environment: str,
    charter: str,
    files: list[Path],
) -> dict[str, Any]:
    return {
        "charter": charter,
        "run_name": evidence_dir.name,
        "commit_sha": _git_commit_sha(),
        "date": _build_date().isoformat(),
        "tester": tester,
        "environment": environment,
        "results": _note_results(evidence_dir),
        "files": _file_records(evidence_dir, files),
    }


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    evidence_dir = args.evidence_dir.resolve()
    if not evidence_dir.is_dir():
        print(f"ERROR: evidence directory not found: {evidence_dir}", file=sys.stderr)
        return 2

    try:
        files = _evidence_files(evidence_dir)
        findings = _scan_for_secrets(evidence_dir, files)
    except OSError as exc:
        print(f"ERROR: could not read evidence directory: {exc}", file=sys.stderr)
        return 2

    if findings:
        print("SECRETS SCAN: REFUSED; suspicious content found:", file=sys.stderr)
        for relative_path, kinds in findings:
            print(f"- {relative_path}: {', '.join(kinds)}", file=sys.stderr)
        return 2

    try:
        payload = _build_payload(
            evidence_dir,
            tester=args.tester,
            environment=args.environment,
            charter=args.charter or evidence_dir.name,
            files=files,
        )
        (evidence_dir / "index.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (evidence_dir / "index.md").write_text(_markdown(payload), encoding="utf-8")
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: could not build evidence index: {exc}", file=sys.stderr)
        return 2

    print(f"Built {evidence_dir / 'index.md'} and {evidence_dir / 'index.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
