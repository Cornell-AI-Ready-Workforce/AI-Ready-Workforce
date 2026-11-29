"""Owner directive (2026-08-23): defensive employment-selection and liability
hedging must not appear on the platform. This guard scans the live code trees
and publish templates for the retired hedge vocabulary so removed copy cannot
quietly return. Dated evidence records, ADRs, and the verbatim consent /
AI-use-policy secrets are intentionally out of scope."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]

SCANNED_TREES = (
    "apps/app/components",
    "apps/app/app",
    "apps/app/lib",
    "apps/api/app",
    "apps/api/scripts",
    "examples/assessments/mint-manifests",
)
SCANNED_SUFFIXES = {".py", ".ts", ".tsx", ".yaml", ".yml"}
PROHIBITED_PHRASES = (
    "employment recommendation",
    "employment decision",
    "hiring instrument",
    "hiring-decision audit",
    "not a stable trait",
    "validated employment claim",
    "not validated for employment",
)
# This guard file names the phrases on purpose.
EXEMPT_PATHS = {Path(__file__).resolve()}


def test_platform_copy_contains_no_retired_hedging() -> None:
    offenders: list[str] = []
    for tree in SCANNED_TREES:
        for path in sorted((REPO_ROOT / tree).rglob("*")):
            if path.suffix not in SCANNED_SUFFIXES or not path.is_file():
                continue
            if path.resolve() in EXEMPT_PATHS or "node_modules" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore").lower()
            for phrase in PROHIBITED_PHRASES:
                if phrase in text:
                    offenders.append(f"{path.relative_to(REPO_ROOT)}: {phrase}")
    assert offenders == [], "retired hedge wording reappeared:\n" + "\n".join(offenders)
