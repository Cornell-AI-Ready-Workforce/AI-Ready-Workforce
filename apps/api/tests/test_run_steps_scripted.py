from scripts import run_steps_scripted as scripted


def test_scripted_seed_installs_the_pack_unit_for_launch(client, tmp_path):
    from app.core.principal_context import PrincipalContext, with_principal
    from app.services.assessment_launch_insert import require_launchable_family
    from app.services.org_directory import ensure_organization

    with with_principal(PrincipalContext(scripted.TENANT, scripted.WORKER, "dev_bootstrap", ("admin",))):
        ensure_organization(scripted.TENANT, slug="ws22-scripted", name="Scripted test")
        family = scripted.seed(out=tmp_path)

    require_launchable_family(family)
    assert family.scoring_unit.version_label == "recovery_day_v1"


def test_configure_can_use_environment_without_reading_any_env_file(monkeypatch):
    from app.core.config import get_settings
    import os
    import dotenv

    for key in ("AIW_DATABASE_URL", "AIW_DATABASE_OWNER_URL", "AIW_MODEL_PROVIDER", "AIW_RUNTIME_ENV",
                "AIW_SESSION_EXECUTOR_BACKEND"):
        monkeypatch.setenv(key, os.environ.get(key, ""))
    reads = []
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: reads.append(args))
    monkeypatch.setitem(scripted.sys.modules, "app.db.session", None)
    monkeypatch.setenv("AIW_DATABASE_URL", "postgresql+psycopg://aiw:aiw@localhost:5433/aiw")
    try:
        scripted.configure(False, provider="smoke", database="aiw_ws22_env_only", load_env=False)
    finally:
        get_settings.cache_clear()
    assert reads == []


def test_open_artifacts_can_open_only_the_named_source(monkeypatch):
    from app.services.candidate_workspace import workspace_service as ws
    from app.api.v1.endpoints import candidate_workspace
    from uuid import UUID

    first = "00000000-0000-0000-0000-000000000001"
    second = "00000000-0000-0000-0000-000000000002"
    monkeypatch.setattr(ws, "list_artifacts", lambda sid: [dict(artifact_id=aid,
        latest_revision=dict(metadata=dict(path=path))) for aid, path in
        ((first, "sources/guide.md"), (second, "sources/rooms.md"))])
    opened = []
    monkeypatch.setattr(candidate_workspace, "get_workspace_artifact", lambda sid, aid, user: opened.append(aid))
    scripted.open_artifacts("sid", "user", sources=True, paths=["sources/guide.md"])
    assert opened == [UUID(first)]
