"""Content-free edit/write diagnosis from stored receipts and revision metadata."""

from datetime import datetime, timedelta, timezone
import json
import re

from alembic import command
import psycopg
import pytest
from sqlalchemy import text

from app.content.formats import FormatError, canonical_write
from app.content.formats.refusals import assistant_write_code
from diagnostic_census_fixtures import HEAD, MARKER, DiagnosticSeed, assert_private, edit_group
from latency_census_fixtures import assert_read_only, line
from rubric_backfill_fixtures import digests, notices, plane
from scripts.apply_schema_one_shot import ONE_SHOTS_DIR, apply_schema_one_shot

__all__ = ["plane"]
FILE = "edit-failure-census-read.sql"
PREFIX = "edit-failure-census-read: "


def entry(revision, **extra):
    return {
        "path": MARKER + "/" + revision,
        "base_revision_id": revision,
        "old_text": MARKER + " absent",
        "new_text": MARKER + " changed",
        **extra,
    }


def test_sql_is_one_read_only_transaction():
    assert_read_only(FILE)


def source_refusal_code():
    with pytest.raises(FormatError) as refused:
        canonical_write(MARKER, {"content_mode": "source_html_v1"})
    return assistant_write_code(refused.value).partition(":")[0]


def test_source_format_refusal_code_is_allowlisted():
    code = source_refusal_code()
    assert code == "source_html_invalid"
    sql = (ONE_SHOTS_DIR / FILE).read_text()
    labels = sql.split("FROM unnest(ARRAY[", 1)[1].split("]) AS codes(label)", 1)[0]
    assert code in re.findall(r"'([a-z_]+)'", labels)
    assert "source_contract_violation" not in labels


@pytest.mark.parametrize("tool", ["edit", "write"])
def test_writer_result_shapes_have_distinct_outcomes(capsys, plane, tool):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        session = seed.session_for("tenant_a")
        revision = seed.artifact("tenant_a", session)
        change = entry(revision, old_text=MARKER)
        if tool == "write":
            change = {"path": MARKER + "/" + revision, "base_revision_id": revision, "content": MARKER + " changed"}
        arguments = {"changes" if tool == "edit" else "files": [change]}
        applied = seed.invocation("tenant_a", session, seed.identity(), 0, tool=tool, arguments=arguments)
        stored = conn.scalar(
            text("SELECT result FROM candidate_workspace_tool_invocations WHERE invocation_id=:id"), {"id": applied}
        )
        assert stored["status"] == "applied" and "ok" not in stored
        compile_error = "edit_text_not_found" if tool == "edit" else "write_file_invalid"
        for status, error in (
            ("completed", compile_error),
            ("failed", "session_not_found"),
            ("requested", None),
        ):
            seed.invocation(
                "tenant_a", session, seed.identity(), 0, tool=tool, status=status, error=error, arguments=arguments
            )
        # Deliberately corrupt a receipt to exercise the unknown-shape bucket.
        seed.invocation(
            "tenant_a", session, seed.identity(), 0, tool=tool, arguments=arguments, result={"status": MARKER}
        )
    lines = notices(capsys, plane, FILE)
    for outcome in ("applied", "recovered_error", "failed", "requested", "other"):
        assert line("tenant_a", "outcome", tool + "__" + outcome, "invocations", 1, prefix=PREFIX) in lines
    group = edit_group(
        tool=tool,
        outcome="applied",
        error="none",
        mode="text" if tool == "edit" else "content",
        size="1_99" if tool == "edit" else "other",
    )
    assert line("tenant_a", "mutation", group, "invocations", 1, prefix=PREFIX) in lines
    assert_private(lines, PREFIX, seed)


def test_source_format_error_is_named_in_write_cell(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        session = seed.session_for("tenant_a")
        revision = seed.artifact("tenant_a", session, format="source_html_v1", status="source")
        seed.invocation(
            "tenant_a",
            session,
            seed.identity(),
            0,
            tool="write",
            error=source_refusal_code(),
            arguments={"files": [{"path": MARKER + "/" + revision, "base_revision_id": revision, "content": MARKER}]},
        )
    lines = notices(capsys, plane, FILE)
    group = edit_group(
        tool="write",
        error="source_html_invalid",
        mode="content",
        format="source_html_v1",
        status="source",
        size="other",
    )
    assert line("tenant_a", "mutation", group, "invocations", 1, prefix=PREFIX) in lines
    assert_private(lines, PREFIX, seed)


@pytest.mark.parametrize("filename", [FILE, "assistant-cache-census-read.sql"])
def test_unprintable_tenant_and_private_identifiers_never_reach_notices(capsys, plane, filename):
    command.upgrade(plane.cfg, HEAD)
    tenant = "tenant private@"
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        session = seed.session_for(tenant)
        revision = seed.artifact(tenant, session)
        seed.invocation(
            tenant,
            session,
            seed.identity(),
            0,
            arguments={"changes": [entry(revision)]},
            error="edit_text_not_found",
        )
        seed.observed_call(tenant, session, seed.identity(), model=MARKER, role=MARKER)
    lines = notices(capsys, plane, filename)
    prefix = filename.removesuffix(".sql") + ": "
    assert any("tenant=unprintable " in value for value in lines)
    assert all(tenant not in value for value in lines)
    assert_private(lines, prefix, seed)


def test_formats_reads_counts_window_and_rollback(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        for tenant, number in (("tenant_a", 2), ("tenant_b", 1)):
            session = seed.session_for(tenant)
            revision = seed.artifact(tenant, session, format="document_v1")
            for _ in range(number):
                turn = seed.identity()
                seed.invocation(
                    tenant,
                    session,
                    turn,
                    0,
                    arguments={"changes": [entry(revision)]},
                    error="artifact_content_not_text",
                )
            seed.invocation(
                tenant,
                session,
                seed.identity(),
                0,
                arguments={"changes": [entry(revision)]},
                error="edit_text_not_found",
            )
            turn = seed.identity()
            seed.invocation(tenant, session, turn, 0, tool="read", result={"revision_id": revision, "content": MARKER})
            seed.invocation(tenant, session, turn, 1, tool="grep", result={"matches": [MARKER]})
            seed.invocation(
                tenant,
                session,
                turn,
                2,
                arguments={"changes": [entry(revision), entry(revision)]},
                error="edit_text_not_found",
            )
            seed.invocation(
                tenant,
                session,
                seed.identity(),
                0,
                arguments={"changes": [entry(revision)]},
                status="failed",
                error="assistant_changeset_prepare_failed",
            )
            seed.invocation(
                tenant,
                session,
                seed.identity(),
                0,
                tool="write",
                status="failed",
                error="unknown",
                at=seed.now - timedelta(days=31),
            )
            seed.invocation(
                tenant,
                session,
                seed.identity(),
                0,
                arguments={"changes": [entry(revision)]},
                error="edit_text_not_found",
                at=seed.now - timedelta(days=31),
            )
    before = digests(plane)
    lines = notices(capsys, plane, FILE)
    for tenant, number in (("tenant_a", 2), ("tenant_b", 1)):
        assert line(tenant, "selection", "edit", "invocations", number + 3, prefix=PREFIX) in lines
        assert line(tenant, "selection", "edit", "not_completed", 1, prefix=PREFIX) in lines
        assert not any("__assistant_changeset_prepare_failed__" in value for value in lines)
        assert (
            line(
                tenant,
                "mutation",
                edit_group(error="artifact_content_not_text", format="document_v1"),
                "invocations",
                number,
                prefix=PREFIX,
            )
            in lines
        )
        assert line(tenant, "mutation", edit_group(format="document_v1"), "invocations", 1, prefix=PREFIX) in lines
        assert (
            line(
                tenant,
                "mutation",
                edit_group(format="document_v1", read="this_turn", grep="true", entries="2_plus"),
                "invocations",
                1,
                prefix=PREFIX,
            )
            in lines
        )
    assert digests(plane) == before
    assert_private(lines, PREFIX, seed)


@pytest.mark.parametrize(
    "size,bucket",
    [
        (0, "0"),
        (1, "1_99"),
        (99, "1_99"),
        (100, "100_999"),
        (999, "100_999"),
        (1000, "1000_9999"),
        (9999, "1000_9999"),
        (10000, "10000_plus"),
    ],
)
def test_old_text_utf8_byte_boundaries(capsys, plane, size, bucket):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        session = seed.session_for("tenant_a")
        revision = seed.artifact("tenant_a", session, age=32)
        old = "é" * (size // 2) + "x" * (size % 2)
        error = "edit_change_invalid" if size == 0 else "edit_text_not_found"
        seed.invocation(
            "tenant_a", session, seed.identity(), 0, arguments={"changes": [entry(revision, old_text=old)]}, error=error
        )
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "mutation", edit_group(size=bucket, error=error), "invocations", 1, prefix=PREFIX) in lines
    assert_private(lines, PREFIX, seed)


def test_modes_carried_reads_cross_tenant_and_invalid_shapes(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        session = seed.session_for("tenant_a")
        foreign = seed.session_for("tenant_b")
        revision = seed.artifact("tenant_a", session, age=32)
        document = seed.artifact("tenant_a", session, format="document_v1")
        foreign_revision = seed.artifact("tenant_b", foreign, format="document_v1")
        seed.invocation(
            "tenant_a",
            session,
            seed.identity(),
            0,
            tool="read",
            result={"revision_id": revision, "content": MARKER},
            at=seed.now - timedelta(days=31),
        )
        seed.invocation(
            "tenant_b",
            foreign,
            seed.identity(),
            0,
            tool="read",
            result={"revision_id": foreign_revision, "content": MARKER},
        )
        for change, error, tool in (
            (
                {
                    "path": MARKER + "/" + document,
                    "base_revision_id": document,
                    "operations": [],
                    "base_content_hash": "a" * 64,
                },
                "document_operation_invalid",
                "edit",
            ),
            ({"path": MARKER + " new", "content": MARKER}, None, "write"),
            ({"path": MARKER + " staged", "staged_output_id": MARKER}, "staged_output_not_visible", "write"),
            ({"path": MARKER}, "edit_change_invalid", "edit"),
        ):
            seed.invocation(
                "tenant_a",
                session,
                seed.identity(),
                0,
                tool=tool,
                arguments={"changes" if tool == "edit" else "files": [change]},
                error=error,
            )
        seed.invocation(
            "tenant_a",
            session,
            seed.identity(),
            0,
            arguments={"changes": [entry(revision)]},
            error="edit_text_not_found",
        )
        seed.invocation(
            "tenant_a", session, seed.identity(), 0, arguments={"changes": [entry(foreign_revision)]}, error=MARKER
        )
        seed.invocation(
            "tenant_a", session, seed.identity(), 0, arguments={"changes": MARKER}, error="edit_changes_invalid"
        )
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "mutation", edit_group(read="carried"), "invocations", 1, prefix=PREFIX) in lines
    assert (
        line(
            "tenant_a",
            "mutation",
            edit_group(error="other", format="unresolved", status="other"),
            "invocations",
            1,
            prefix=PREFIX,
        )
        in lines
    )
    for mode in ("operations", "content", "staged", "neither"):
        assert any("__" + mode + "__" in value for value in lines)
    assert line("tenant_a", "selection", "edit", "entries_invalid", 1, prefix=PREFIX) in lines
    assert_private(lines, PREFIX, seed)


def test_period_boundaries_and_status_allowlist(capsys, plane, tmp_path):
    command.upgrade(plane.cfg, HEAD)
    end = datetime(2026, 11, 15, tzinfo=timezone.utc)
    periods = [
        (datetime(2026, 11, 3, 23, 59, 59, tzinfo=timezone.utc), "before_20261104"),
        (datetime(2026, 11, 4, tzinfo=timezone.utc), "20261104_20261110"),
        (datetime(2026, 11, 10, 23, 59, 59, tzinfo=timezone.utc), "20261104_20261110"),
        (datetime(2026, 11, 11, tzinfo=timezone.utc), "on_or_after_20261111"),
    ]
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        seed.now = end - timedelta(minutes=5)
        session = seed.session_for("tenant_a")
        revision = seed.artifact("tenant_a", session, age=20)
        for at, _ in periods:
            seed.invocation(
                "tenant_a",
                session,
                seed.identity(),
                0,
                at=at,
                arguments={"changes": [entry(revision)]},
                error="edit_text_not_found",
            )
        for status in ("read_only", "source", "generated_evidence", MARKER):
            base = seed.artifact("tenant_a", session, status=status)
            error = "edit_text_not_found" if status == MARKER else "artifact_read_only"
            seed.invocation("tenant_a", session, seed.identity(), 0, arguments={"changes": [entry(base)]}, error=error)
    sql = (ONE_SHOTS_DIR / FILE).read_text()
    sql = sql.replace(
        "transaction_timestamp() - interval '30 days'", "timestamptz '2026-11-15 00:00:00+00' - interval '30 days'"
    )
    sql = sql.replace("transaction_timestamp()", "timestamptz '2026-11-15 00:00:00+00'")
    (tmp_path / FILE).write_text(sql)
    capsys.readouterr()
    apply_schema_one_shot(database_url=plane.url, filename=FILE, one_shots_dir=tmp_path)
    lines = [value.removeprefix("schema-one-shot: NOTICE ") for value in capsys.readouterr().out.splitlines()]
    assert line("tenant_a", "mutation", edit_group(period="before_20261104"), "invocations", 1, prefix=PREFIX) in lines
    assert (
        line("tenant_a", "mutation", edit_group(period="20261104_20261110"), "invocations", 2, prefix=PREFIX) in lines
    )
    for status in ("read_only", "source", "generated_evidence"):
        assert (
            line(
                "tenant_a",
                "mutation",
                edit_group(error="artifact_read_only", status=status),
                "invocations",
                1,
                prefix=PREFIX,
            )
            in lines
        )
    assert line("tenant_a", "mutation", edit_group(status="other"), "invocations", 1, prefix=PREFIX) in lines
    assert_private(lines, PREFIX, seed)


@pytest.mark.parametrize("column", ["arguments", "result", "read_result"])
def test_unrelated_null_escape_is_counted_not_parsed(capsys, plane, column):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        session = seed.session_for("tenant_a")
        revision = seed.artifact("tenant_a", session)
        read = seed.invocation(
            "tenant_a", session, seed.identity(), 0, tool="read", result={"revision_id": revision, "text": MARKER}
        )
        mutation = seed.invocation(
            "tenant_a",
            session,
            seed.identity(),
            0,
            arguments={"changes": [entry(revision)]},
            error="edit_text_not_found",
        )
        target, field = (read, "result") if column == "read_result" else (mutation, column)
        value = {
            "unrelated": MARKER + "\x00",
            "ok": False,
            "error_code": "edit_text_not_found",
            "changes": [entry(revision)],
            "revision_id": revision,
        }
        conn.execute(
            text(
                f"UPDATE candidate_workspace_tool_invocations SET {field}=CAST(:value AS json) WHERE invocation_id=:id"
            ),
            {"value": json.dumps(value), "id": target},
        )
    lines = notices(capsys, plane, FILE)
    group = "read" if column == "read_result" else "edit"
    metric = "result_invalid" if column != "arguments" else "arguments_invalid"
    assert line("tenant_a", "selection", group, metric, 1, prefix=PREFIX) in lines
    assert_private(lines, PREFIX, seed)


@pytest.mark.parametrize("revision", ["20261111_0001_judge_checkpoints", "20261115_0001_score_promotions", "wrong"])
def test_refuses_other_revisions_before_notices(capsys, plane, revision):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num=:revision"), {"revision": revision})
    with pytest.raises(psycopg.Error, match=HEAD) as raised:
        notices(capsys, plane, FILE)
    assert raised.value.sqlstate == "EFR01"
    assert "NOTICE" not in capsys.readouterr().out
