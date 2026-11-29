"""Core job modules depend on the catalog interface, never on scope implementations."""

import ast
from pathlib import Path

import pytest


SERVICES = Path(__file__).resolve().parents[1] / "app/services"
CORE_MODULES = (
    "jobs", "job_types", "job_errors", "job_dispatch", "job_queue_metrics", "job_defaults", "job_lifecycle",
    "job_claim",
)


def _import_targets(path: Path):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                module = ".".join(("app", "services")[:3 - node.level] + tuple(module.split(".")))
                module = module.rstrip(".")
            yield node.lineno, module
            for alias in node.names:
                yield node.lineno, f"{module}.{alias.name}"


def _scope_modules() -> set[str]:
    core = {f"app.services.{name}" for name in (*CORE_MODULES, "job_catalog")}
    modules = {
        target for _, target in _import_targets(SERVICES / "job_catalog.py")
        if target.startswith("app.services.")
        and not any(target == name or target.startswith(name + ".") for name in core)
    }
    scope_prefixes = (
        "scor", "steps", "feedback", "generat", "assessment", "candidate_workspace",
        "candidate_debrief", "email", "invite", "org_invite", "redteam", "task_quality",
        "source_pack", "fairness", "interpretation", "evidence", "export", "memory",
        "session_digest", "session_segments", "deliverable",
        "cowork", "oral", "instrument_snapshot", "participant_identity", "ai_collaboration",
        "review_policy", "employer_read", "demo_fixtures", "context_injection",
        "analytics_events", "evaluation_job", "candidate_memory", "research_export", "session_timebox",
    )
    modules.update(
        f"app.services.{path.stem}" for path in SERVICES.iterdir()
        if (path.is_dir() or path.suffix == ".py") and path.stem.startswith(scope_prefixes)
    )
    modules.update({
        "app.core.assessment_runs_common", "app.content.candidate_workspace_identity",
        "app.content.document_compilation", "app.content.document_operations", "app.schemas.documents",
        "app.projections", "app.repositories.runtime.scoring_repository",
        "app.repositories.runtime.session_repository", "app.repositories.session_clock",
    })
    return modules


@pytest.mark.parametrize("module", CORE_MODULES)
def test_core_job_modules_do_not_import_scope_implementations(module):
    scopes = _scope_modules()
    forbidden = sorted({
        (line, target) for line, target in _import_targets(SERVICES / f"{module}.py")
        if any(target == scope or target.startswith(scope + ".") for scope in scopes)
    })
    assert not forbidden, f"{module}.py imports scope implementations: {forbidden}"
