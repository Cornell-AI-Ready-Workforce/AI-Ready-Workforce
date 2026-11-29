import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.content.formats import FormatUnknownError, STORED_FORMATS, resolve_format
from app.db.session import SessionLocal
from app.models.workspace import CandidateWorkspaceArtifactModel, CandidateWorkspaceArtifactRevisionModel
from app.services.org_directory import ensure_organization
from helpers import create_frozen_session

ROOT = Path(__file__).resolve().parents[3]
DECK = "<!DOCTYPE html><html><body><main data-deck></main></body></html>"
DOCUMENT = {"schema_version": "document_v1", "presentation_type": "document", "presentation": {}, "blocks": []}
# (artifact_type, title, metadata, content, expected format); a None content is a purged body,
# and a None format is a content mode that names no registered format.
ROWS = (
    ("txt", "outputs/a.txt", {"path": "outputs/a.txt"}, "Plain", "text"),
    ("csv", "outputs/b.md", {"content_mode": " FULL "}, "a,b", "csv"),
    ("text", "ignored.md", {"path": " outputs\\Data.CSV "}, "a,b", "csv"),
    ("json", "outputs/c.json", {}, {"a": [1, None]}, "json"),
    ("document", "outputs/d.xlsx", {"path": "outputs/d.xlsx"}, "Sheet", "workbook"),
    ("html", "outputs/e.md", {}, "<p>x</p>", "html_text"),
    ("html", "outputs/deck.html", {"content_mode": "deck_html_v1"}, DECK, "deck_html_v1"),
    ("document", "outputs/f.md", {}, DOCUMENT, "document_v1"),
    ("document", "outputs/g.md", {"content_mode": "document_v1"}, {"blocks": []}, "document_v1"),
    ("pdf", "outputs/h.pdf", {}, {"encoding": "base64", "data": "AA=="}, "binary"),
    ("pdf", "outputs/i.pdf", {}, {"encoding": "base64", "data": "AA==", "sha256": "x"}, "text"),
    ("html", "outputs/j.html", {"content_mode": "deck_html_v1"}, None, "deck_html_v1"),
    ("pdf", "outputs/k.pdf", {}, None, "purged_unknown"),
    ("txt", "outputs/l.txt", {"content_mode": "workbook"}, None, "purged_unknown"),
    ("md", "no-extension", {}, "Plain", "text"),
    ("txt", "outputs/m.txt", {"content_mode": "workbook"}, "Body", None),
    # Every format marker names its format, retained or purged.
    ("html", "outputs/n.html", {"content_mode": "output_html_v1"}, "<p>x</p>", "output_html_v1"),
    ("html", "outputs/o.html", {"content_mode": "output_html_v1"}, None, "output_html_v1"),
    ("html", "sources/p.html", {"content_mode": "source_html_v1"}, "<p>x</p>", "source_html_v1"),
    ("html", "sources/q.html", {"content_mode": "source_html_v1"}, None, "source_html_v1"),
    # A NUL escape anywhere in the JSON must not stop the backfill (#420).
    ("pdf", "outputs/n.pdf", {}, {"encoding": "base64", "data": "A\x00A="}, "binary"),
    ("document", "outputs/o.md", {}, {**DOCUMENT, "x\x00": "a\x00b"}, "document_v1"),
    ("txt", "outputs/p.txt", {"path": "outputs/p.txt", "note": "a\x00b"}, "Pl\x00ain", "text"),
    ("text", "ignored.md", {"path": "outputs/q\x00.csv"}, "a,b", "csv"),
    # A non-string path reads as Python str() when truthy (text) and falls back to the title when falsy.
    *(("text", "a.csv", {"path": path}, "a,b", "text") for path in (123, 1.5, True, ["x.json"], {"a": "x.json"})),
    *(("text", "a.csv", {"path": path}, "a,b", "csv") for path in (0, 0.0, False, [], {}, None)),
)
CONSTRAINT = "SELECT convalidated FROM pg_constraint WHERE conname = 'ck_candidate_workspace_revision_format'"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"apps/api/alembic/versions/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _one_shot(name):
    return (ROOT / "deploy/aws/one-shots" / name).read_text()


def _sql(name):
    body = _one_shot(name).split("-- Reverse", 1)[0].replace("BEGIN;\n", "", 1)
    return body.rsplit("COMMIT;", 1)[0]


def _rows(sessions):
    now = datetime.now(timezone.utc)
    artifacts, revisions, expected = [], [], {}
    for index, (artifact_type, title, metadata, content, format_id) in enumerate(ROWS):
        session = sessions[index % 2]
        artifact_id, revision_id = str(uuid4()), str(uuid4())
        artifacts.append(dict(artifact_id=artifact_id, tenant_id=session.tenant_id, session_id=str(session.id),
                              artifact_type=artifact_type, title=title, status="active", latest_revision_id=revision_id,
                              created_by_actor="system", created_at=now, updated_at=now))
        revisions.append(dict(revision_id=revision_id, tenant_id=session.tenant_id, session_id=str(session.id),
                              artifact_id=artifact_id, revision_number=1, content=content, content_hash="0" * 64,
                              metadata=metadata, created_by_actor="system", creation_reason="system_seed",
                              content_purged_at=now if content is None else None, created_at=now))
        # The runtime resolver and the backfill agree on every row.
        resolve = lambda: resolve_format({"artifact_type": artifact_type, "title": title},
                                         {"content": content, "metadata": metadata}).format_id
        if format_id is None:
            with pytest.raises(FormatUnknownError):
                resolve()
        else:
            assert resolve() == format_id
        expected[revision_id] = format_id
    return artifacts, revisions, expected


def _formats(connection):
    connection.execute(text("RESET ROLE"))
    return dict(connection.execute(text("SELECT revision_id, format FROM candidate_workspace_artifact_revisions")).all())


@pytest.mark.parametrize("deployment", ["alembic", "one_shot"])
def test_revision_format_backfills_in_resumable_batches_then_validates(client, deployment):
    predecessor, target = "20261102_0001_scenario_revs", "20261102_0001_revision_format"
    migration = _load(target)
    assert migration.down_revision == predecessor and migration.FORMATS == STORED_FORMATS
    assert migration.COLUMN_SQL in _one_shot("revision-format.sql")
    assert migration.BACKFILL_SQL in _one_shot("revision-format-backfill.sql")
    validate_sql = _one_shot("revision-format-validate.sql")
    assert migration.PENDING_SQL in validate_sql and migration.VALIDATE_SQL in validate_sql
    reverse_sql = "\n".join(line.removeprefix("-- ") for line in _one_shot("revision-format.sql").split(
        "-- Reverse", 1)[1].splitlines()[1:] if line not in {"-- BEGIN;", "-- COMMIT;"})
    sessions = []
    for tenant_id in ("tenant_a", "tenant_b"):
        ensure_organization(tenant_id)
        sessions.append(create_frozen_session(tenant_id=tenant_id))
    artifacts, revisions, expected = _rows(sessions)
    owner = "revision_format_migration_" + uuid4().hex
    with SessionLocal() as db:
        connection = db.connection()
        with Operations.context(MigrationContext.configure(connection)):
            migration.downgrade()
        connection.execute(text("UPDATE alembic_version SET version_num = :version"), {"version": predecessor})
        connection.execute(CandidateWorkspaceArtifactModel.__table__.insert(), artifacts)
        connection.execute(CandidateWorkspaceArtifactRevisionModel.__table__.insert(), revisions)
        connection.execute(text(f"CREATE ROLE {owner} NOSUPERUSER NOBYPASSRLS"))
        connection.execute(text(f"GRANT USAGE, CREATE ON SCHEMA public TO {owner}"))
        for table in ("candidate_workspace_artifact_revisions", "candidate_workspace_artifacts"):
            connection.execute(text(f"ALTER TABLE {table} OWNER TO {owner}"))
        connection.execute(text(f"GRANT SELECT ON organizations TO {owner}"))
        connection.execute(text(f"GRANT SELECT, UPDATE ON alembic_version TO {owner}"))
        connection.execute(text("SELECT set_config('app.current_tenant_id', '', true)"))
        connection.execute(text(f"SET LOCAL ROLE {owner}"))
        assert connection.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user")).one() == (False, False)
        if deployment == "alembic":
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
        else:
            with pytest.raises(DBAPIError, match=f"alembic_version was not {predecessor}"), connection.begin_nested():
                connection.execute(text("UPDATE alembic_version SET version_num = 'wrong'"))
                connection.exec_driver_sql(_sql("revision-format.sql"))
            connection.exec_driver_sql(_sql("revision-format.sql"))
            assert connection.scalar(text(CONSTRAINT)) is False
            assert set(_formats(connection).values()) == {None}
            connection.execute(text(f"SET LOCAL ROLE {owner}"))
            # Small batches prove each run resumes where the last stopped.
            connection.execute(text("SELECT set_config('aiw.revision_format_batch', '4', true)"))
            runs = 0
            while True:
                connection.exec_driver_sql(_sql("revision-format-backfill.sql"))
                runs += 1
                try:
                    with connection.begin_nested():
                        connection.exec_driver_sql(_sql("revision-format-validate.sql"))
                    break
                except DBAPIError as exc:
                    assert "still need a format" in str(exc) and runs < 10
            assert runs == 9
        assert connection.scalar(text("SELECT current_setting('app.current_tenant_id')")) == ""
        assert connection.scalar(text(CONSTRAINT)) is True
        assert _formats(connection) == expected
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(text("UPDATE candidate_workspace_artifact_revisions SET format = 'pdf'"))
        # Rows an older image writes during the roll are filled by later runs.
        for revision in revisions[:2]:
            connection.execute(text("UPDATE candidate_workspace_artifact_revisions SET format = NULL WHERE revision_id = :id"),
                               {"id": revision["revision_id"]})
        connection.execute(text(f"SET LOCAL ROLE {owner}"))
        connection.execute(text("SELECT set_config('aiw.revision_format_batch', '1', true)"))
        connection.execute(text(migration.BACKFILL_SQL))
        with pytest.raises(DBAPIError, match="1 revisions still need a format"), connection.begin_nested():
            connection.execute(text(migration.PENDING_SQL))
        connection.execute(text(migration.BACKFILL_SQL))
        connection.execute(text(migration.PENDING_SQL))
        assert _formats(connection) == expected
        connection.execute(text(f"SET LOCAL ROLE {owner}"))
        if deployment == "alembic":
            with Operations.context(MigrationContext.configure(connection)):
                migration.downgrade()
        else:
            connection.exec_driver_sql(reverse_sql)
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == predecessor
        assert list(connection.scalars(text(
            "SELECT relforcerowsecurity FROM pg_class WHERE oid = 'candidate_workspace_artifact_revisions'::regclass"
        ))) == [True]
        assert connection.scalar(text("SELECT count(*) FROM information_schema.columns WHERE "
                                      "table_name='candidate_workspace_artifact_revisions' AND column_name='format'")) == 0
        connection.execute(text("RESET ROLE"))
        assert connection.scalar(text("SELECT count(*) FROM candidate_workspace_artifact_revisions")) == len(ROWS)
        db.rollback()


def test_revision_format_alembic_backfill_reaches_the_bound_isolated_tenant(client):
    """An isolated data plane has no organizations row; tenant_migration binds its tenant."""
    from alembic.config import Config
    from alembic.runtime.environment import EnvironmentContext

    migration = _load("20261102_0001_revision_format")
    session = create_frozen_session(tenant_id="tenant_isolated")
    artifacts, revisions, expected = _rows([session, session])
    with SessionLocal() as db:
        connection = db.connection()
        assert connection.scalar(text("SELECT count(*) FROM organizations WHERE id = 'tenant_isolated'")) == 0
        with Operations.context(MigrationContext.configure(connection)):
            migration.downgrade()
        connection.execute(CandidateWorkspaceArtifactModel.__table__.insert(), artifacts)
        connection.execute(CandidateWorkspaceArtifactRevisionModel.__table__.insert(), revisions)
        for bound, formats in ((None, dict.fromkeys(expected)), ("tenant_isolated", expected)):
            config = Config()
            config.attributes["migration_tenant_id"] = bound
            environment = EnvironmentContext(config, None)
            with connection.begin_nested() as attempt:
                with Operations.context(MigrationContext.configure(connection, environment_context=environment)):
                    migration.upgrade()
                assert _formats(connection) == formats
                if bound is None:
                    attempt.rollback()
        db.rollback()
