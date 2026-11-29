from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
LEGACY_BRAND_TERMS = (("Moon" + "shot"), ("moon" + "shot"), ("MOON" + "SHOT"))
SKIP_SUFFIXES = {
    ".gif",
    ".ico",
    ".jpeg",
    ".jpg",
    ".pdf",
    ".png",
    ".pptx",
    ".sqlite",
    ".woff",
    ".woff2",
}


@dataclass(frozen=True)
class RebrandViolation:
    path: str
    line_number: int | None
    term: str
    location: str


def tracked_paths(repo_root: Path = REPO_ROOT) -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files"],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
    )
    return [repo_root / line for line in result.stdout.splitlines() if line.strip()]


def find_rebrand_violations(
    repo_root: Path = REPO_ROOT,
    paths: list[Path] | None = None,
) -> list[RebrandViolation]:
    violations: list[RebrandViolation] = []
    candidate_paths = paths if paths is not None else tracked_paths(repo_root)
    for path in candidate_paths:
        relative = path.relative_to(repo_root).as_posix()
        for term in LEGACY_BRAND_TERMS:
            if term in relative:
                violations.append(
                    RebrandViolation(
                        path=relative,
                        line_number=None,
                        term=term,
                        location="path",
                    )
                )
        # git ls-files lists symlinks; one that points at a directory has no text to scan.
        if not path.is_file():
            continue
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for line_number, line in enumerate(text.splitlines(), start=1):
            for term in LEGACY_BRAND_TERMS:
                if term in line:
                    violations.append(
                        RebrandViolation(
                            path=relative,
                            line_number=line_number,
                            term=term,
                            location="content",
                        )
                    )
    return violations


def main() -> int:
    violations = find_rebrand_violations()
    if violations:
        print("rebrand-contract: FAIL")
        for violation in violations[:50]:
            line = "" if violation.line_number is None else f":{violation.line_number}"
            print(f"- {violation.path}{line} ({violation.location})")
        if len(violations) > 50:
            print(f"... {len(violations) - 50} more")
        return 1
    print("rebrand-contract: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
