"""Counts-only retirement census contracts and PostgreSQL behavior."""
from __future__ import annotations

import json
import re
from uuid import uuid4

from alembic import command
import psycopg
import pytest
from sqlalchemy import text

from app.services.job_error_codes import _JOB_ERROR_CODES
from scripts.apply_schema_one_shot import ONE_SHOTS_DIR, apply_schema_one_shot
from tests.library_org_read_fixtures import LibrarySeed
from tests.rubric_backfill_fixtures import Seed, digests, notices, plane

__all__ = ["plane"]
FILE = "retirement-census-read.sql"
PREFIX = "retirement-census-read: "
REVISION = "20261111_0001_judge_checkpoints"
REVISIONS = (REVISION, "20261115_0001_score_promotions", "20261113_0001_call_metrics", "20261202_0001_query_indexes")
MARKER = "census-private"
SESSION_STATUSES = ("active", "scored", "submitted", "void", "other")
RUN_STATUSES = ("completed", "running", "failed", "other")
CODES = tuple(sorted(code for code in _JOB_ERROR_CODES if code.startswith("moves_")))
ESTIMATE_TABLES = ("sessions", "assessment_participants", "job_runs", "job_attempts", "score_runs", "score_results")


def expected(**counts: int) -> list[str]:
    labels = [f"{group} {preview} {status}" for group in ("deck_sessions", "deck_material_sessions")
              for preview in ("non-preview", "preview") for status in SESSION_STATUSES]
    labels += ["excluded_snapshot_nul"]
    labels += [f"{table} {code}" for table in ("job_runs", "job_attempts") for code in (*CODES, "other")]
    labels += [f"lab_import_runs {status}" for status in RUN_STATUSES]
    labels += ["served_moves_v1_results"]
    assert counts.keys() <= set(labels)
    return [PREFIX + f"{label} {counts.get(label, 0)}" for label in labels]


def assert_counts(lines: list[str], **counts: int) -> None:
    assert lines[:-len(ESTIMATE_TABLES)] == expected(**counts)
    for line, table in zip(lines[-len(ESTIMATE_TABLES):], ESTIMATE_TABLES, strict=True):
        assert re.fullmatch(re.escape(PREFIX + f"planner_estimate {table} ") + r"(?:-1|[0-9]+)", line), line


def material(mode="deck_html_v1", visible=True, deliverable="deck") -> dict:
    return {"id": MARKER, "content": MARKER, "metadata": {
        "content_mode": mode, "candidate_visible": visible, "deliverable": deliverable}}


def session(seed, tenant, family, rubric, *, status="active", preview=False, snapshot=None):
    sid = seed.session(tenant, family, rubric)
    # Keep the typed projection valid while exercising malformed frozen JSON independently.
    value = {"pack": {"materials": [material()]}} if snapshot is None else snapshot
    seed.conn.execute(text("""UPDATE sessions SET status = :status, is_preview = :preview,
        instrument_snapshot = CAST(:snapshot AS json), candidate_id = :marker WHERE id = :id"""),
        {"id": sid, "status": status, "preview": preview, "snapshot": json.dumps(value), "marker": MARKER})
    return sid


def base(conn, tenant=MARKER):
    seed = Seed(conn)
    seed.org(tenant)
    rubric = seed.rubric()
    return seed, tenant, seed.family(tenant, rubric), rubric


def job(seed, tenant, run_code=None, attempt_code=None):
    jid = str(uuid4())
    seed.conn.execute(text("""INSERT INTO job_runs (id, tenant_id, created_by, job_type, target_type, target_id,
        status, request_payload, error_code, error_detail, created_at, updated_at)
        VALUES (:id, :tenant, :marker, :marker, :marker, :marker, 'failed_permanent', '{}'::json,
        :code, :detail, now(), now())"""),
        {"id": jid, "tenant": tenant, "marker": MARKER, "code": run_code, "detail": MARKER})
    if attempt_code is not None:
        seed.conn.execute(text("""INSERT INTO job_attempts (id, tenant_id, job_id, attempt_no, status,
            error_code, error_detail, started_at) VALUES (:id, :tenant, :job, 1, 'failed', :code, :detail, now())"""),
            {"id": str(uuid4()), "tenant": tenant, "job": jid, "code": attempt_code, "detail": MARKER})


def score(seed, tenant, sid, rubric, *, mode="lab_import", status="completed", current=False, protocol=None):
    rid = str(uuid4())
    seed.conn.execute(text("""INSERT INTO score_runs (id, tenant_id, session_id, scorer_version, rubric_record_id,
        rubric_version, status, is_current, mode, model_id_served, created_at)
        VALUES (:id, :tenant, :session, :marker, :rubric, :marker, :status, :current, :mode, :marker, now())"""),
        {"id": rid, "tenant": tenant, "session": sid, "rubric": rubric, "marker": MARKER,
         "status": status, "current": current, "mode": mode})
    if protocol is not None:
        seed.conn.execute(text("""INSERT INTO score_results (id, tenant_id, session_id, score_run_id, scoring_protocol,
            objective_metrics, dimension_scores, confidence, needs_human_review, scorer_version, rubric_version,
            task_family_version, model_id, trigger_codes, trigger_impacts, scored_at, llm_traces, dimension_evidence)
            VALUES (:id, :tenant, :session, :run, :protocol, '{}'::json, '{}'::json, 1, false, :marker, :marker,
            :marker, :marker, '[]'::json, '[]'::json, now(), '[]'::json, '{}'::json)"""),
            {"id": str(uuid4()), "tenant": tenant, "session": sid, "run": rid, "protocol": protocol, "marker": MARKER})


def test_transaction_and_declared_codes_cannot_drift():
    sql = (ONE_SHOTS_DIR / FILE).read_text()
    body = re.sub(r"--[^\n]*", "", sql)
    assert body.lstrip().startswith("BEGIN;\nSET TRANSACTION READ ONLY;\n")
    assert body.rstrip().endswith("ROLLBACK;")
    assert "SET LOCAL statement_timeout = '300s';\nSET LOCAL lock_timeout = '5s';" in body
    assert not re.search(r"\b(?:INSERT|UPDATE|DELETE|MERGE|CREATE|ALTER|DROP|TRUNCATE|GRANT|REVOKE|CALL)\b|"
                         r"\bSET\s+ROLE\b|\brow_security\b", body, re.I)
    declared = re.search(r"moves_codes text\[\] := ARRAY\[(.*?)\];", sql, re.S)
    assert declared is not None
    assert re.findall(r"'([^']+)'", declared[1]) == list(CODES)


def test_handlers_have_only_fixed_error_messages():
    sql = (ONE_SHOTS_DIR / FILE).read_text()
    assert not any(word in sql for word in ("SQLERRM", "PG_EXCEPTION_DETAIL", "PG_EXCEPTION_CONTEXT",
                                           "GET STACKED DIAGNOSTICS"))
    handlers = re.findall(r"\nEXCEPTION\n(.*?)\nEND \$\$;", sql, re.S)
    assert len(handlers) == sql.count("DO $$") == 2
    fixed = re.compile(r"RAISE EXCEPTION USING ERRCODE = (?:'(\w{5})'|SQLSTATE), MESSAGE = 'retirement-census-read: "
                       r"failed: SQLSTATE (?:\1 \w+|' \|\| SQLSTATE\s+\|\| ' other); nothing read';")
    for handler, own in zip(handlers, (["SQLSTATE 'RCR01'"], []), strict=True):
        branches = re.split(r"\n {4}WHEN ", handler)[1:]
        assert [branch.split(" THEN", 1)[0] for branch in branches] == [
            *own, "lock_not_available", "query_canceled", "deadlock_detected", "OTHERS"]
        if own:
            assert branches[0].split(" THEN", 1)[1].strip() == "RAISE;"
        assert all(fixed.fullmatch(branch.split(" THEN", 1)[1].strip()) for branch in branches[len(own):])


def test_empty_database_prints_every_fixed_notice(capsys, plane):
    command.upgrade(plane.cfg, REVISION)
    assert_counts(notices(capsys, plane, FILE))


@pytest.mark.parametrize("revision", REVISIONS)
def test_counts_each_group_and_withholds_stored_values(capsys, plane, revision):
    command.upgrade(plane.cfg, revision)
    counts = {}
    with plane.engine.begin() as conn:
        args = base(conn)
        seed, tenant, family, rubric = args
        for preview in (False, True):
            for status in SESSION_STATUSES:
                session(*args, status=MARKER if status == "other" else status, preview=preview)
                counts[f"deck_sessions {'preview' if preview else 'non-preview'} {status}"] = 1
                counts[f"deck_material_sessions {'preview' if preview else 'non-preview'} {status}"] = 1
        for code in CODES:
            # Isolate the two columns: matching codes never share the same job.
            job(seed, tenant, run_code=code)
            job(seed, tenant, attempt_code=code)
            counts[f"job_runs {code}"] = counts[f"job_attempts {code}"] = 1
        job(seed, tenant, run_code="moves_" + MARKER, attempt_code="moves_" + MARKER)
        job(seed, tenant, run_code="movesX" + MARKER, attempt_code="movesX" + MARKER)
        job(seed, tenant, run_code=MARKER, attempt_code=MARKER)
        counts["job_runs other"] = counts["job_attempts other"] = 1
        sid = session(*args, snapshot={})
        for status in RUN_STATUSES:
            score(seed, tenant, sid, rubric, status=MARKER if status == "other" else status)
            counts[f"lab_import_runs {status}"] = 1
        score(seed, tenant, sid, rubric, mode=MARKER, current=True, protocol="moves_v1")
        score(seed, tenant, sid, rubric, mode="live", protocol="moves_v1")
        score(seed, tenant, sid, rubric, mode="live", protocol="steps_v1")
        # A current result on an incomplete run must not count as served.
        other_sid = session(*args, snapshot={})
        score(seed, tenant, other_sid, rubric, mode="live", status="running", current=True, protocol="moves_v1")
        third_sid = session(*args, snapshot={})
        score(seed, tenant, third_sid, rubric, mode="live", current=True, protocol="steps_v1")
        counts["served_moves_v1_results"] = 1
    before = digests(plane)
    capsys.readouterr()
    apply_schema_one_shot(database_url=plane.url, filename=FILE)
    captured = capsys.readouterr()
    lines = [line.removeprefix("schema-one-shot: NOTICE ") for line in captured.out.splitlines()]
    assert_counts(lines, **counts)
    assert captured.out == "".join("schema-one-shot: NOTICE " + line + "\n" for line in lines)
    assert captured.err == ""
    assert not any(value in captured.out + captured.err for value in (MARKER, sid, other_sid, third_sid, family, rubric))
    assert digests(plane) == before


@pytest.mark.parametrize("session_preview,participant_preview", [(False, False), (True, False),
    (False, True), (True, True)])
def test_either_preview_marker_splits_decks_and_excludes_served_scores(
    capsys, plane, session_preview, participant_preview
):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        seed = LibrarySeed(conn, MARKER)
        _, sid = seed.participant("active", session_preview=session_preview, preview=participant_preview)
        conn.execute(text("UPDATE sessions SET instrument_snapshot = CAST(:snapshot AS json) WHERE id = :id"),
                     {"id": sid, "snapshot": json.dumps({"pack": {"materials": [material()]}})})
        score(seed, seed.tenant, sid, seed.rubric_id, mode="live", current=True, protocol="moves_v1")
    preview = session_preview or participant_preview
    label = "preview" if preview else "non-preview"
    assert_counts(notices(capsys, plane, FILE), **{
        f"deck_sessions {label} active": 1, f"deck_material_sessions {label} active": 1,
        "served_moves_v1_results": int(not preview)})


def test_missing_planner_relation_fails_without_notices(capsys, plane):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        # With no registered tenant, only the estimate loop can touch the missing relation.
        for table in ("organizations", "tenant_public_profiles", "job_dispatch_summary"):
            assert conn.scalar(text(f"SELECT count(*) FROM public.{table}")) == 0
        assert not conn.scalar(text("SELECT current_setting('aiw.migration_tenant_id', true)"))
        # The last estimate fails after five successful reads, before any NOTICE can escape.
        conn.execute(text("ALTER TABLE score_results RENAME TO census_hidden_score_results"))
    capsys.readouterr()
    with pytest.raises(psycopg.Error) as raised:
        apply_schema_one_shot(database_url=plane.url, filename=FILE)
    assert_fixed_error(raised.value, capsys, "42P01", "other")


def test_read_only_transaction_rejects_a_real_write(capsys, plane, tmp_path):
    command.upgrade(plane.cfg, REVISION)
    sql = (ONE_SHOTS_DIR / FILE).read_text().replace(
        "DO $$ BEGIN", "UPDATE organizations SET name = 'changed';\nDO $$ BEGIN", 1)
    (tmp_path / FILE).write_text(sql)
    before = digests(plane)
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        apply_schema_one_shot(database_url=plane.url, filename=FILE, one_shots_dir=tmp_path)
    assert "NOTICE" not in capsys.readouterr().out
    assert digests(plane) == before


@pytest.mark.parametrize("versions", [[], ["wrong"], [REVISION, "wrong"],
    ["20261110_0003_assignment_modes"]])
def test_revision_refusal_precedes_census_reads(capsys, plane, versions):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        conn.execute(text("DELETE FROM alembic_version"))
        for version in versions:
            conn.execute(text("INSERT INTO alembic_version VALUES (:v)"), {"v": version})
        # If the census is reached, it fails with undefined_table instead of its own guard code.
        conn.execute(text("ALTER TABLE sessions RENAME TO census_hidden_sessions"))
    with pytest.raises(psycopg.Error) as raised:
        notices(capsys, plane, FILE)
    assert raised.value.sqlstate == "RCR01"
    assert raised.value.diag.message_primary == (
        f"alembic_version was not one of {', '.join(REVISIONS)} before this one-shot")
    assert "NOTICE" not in capsys.readouterr().out


@pytest.mark.parametrize("hold,lock,statement,state,label", [
    ("sessions", "100ms", "300s", "55P03", "lock_not_available"),
    ("job_attempts", "30s", "100ms", "57014", "query_canceled"),
    ("alembic_version", "100ms", "300s", "55P03", "lock_not_available"),
])
def test_real_timeouts_withhold_context(capsys, plane, tmp_path, hold, lock, statement, state, label):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        base(conn)
    sql = (ONE_SHOTS_DIR / FILE).read_text().replace("lock_timeout = '5s'", f"lock_timeout = '{lock}'")
    (tmp_path / FILE).write_text(sql.replace("statement_timeout = '300s'", f"statement_timeout = '{statement}'"))
    capsys.readouterr()
    with plane.engine.connect() as holder, holder.begin():
        holder.execute(text(f"LOCK TABLE {hold} IN ACCESS EXCLUSIVE MODE"))
        with pytest.raises(psycopg.Error) as raised:
            apply_schema_one_shot(database_url=plane.url, filename=FILE, one_shots_dir=tmp_path)
    assert_fixed_error(raised.value, capsys, state, label)


def assert_fixed_error(error, capsys, state, label):
    assert error.sqlstate == state
    assert error.diag.message_primary == PREFIX + f"failed: SQLSTATE {state} {label}; nothing read"
    assert re.fullmatch(r"PL/pgSQL function inline_code_block line \d+ at RAISE", error.diag.context)
    assert error.diag.message_detail is error.diag.message_hint is None
    output = capsys.readouterr()
    assert output.out == output.err == ""
    assert MARKER not in str(error)


@pytest.mark.parametrize("block", ["guard", "census"])
@pytest.mark.parametrize("state,label", [("55P03", "lock_not_available"), ("57014", "query_canceled"),
    ("40P01", "deadlock_detected"), ("22023", "other")])
def test_each_error_handler_discards_stored_diagnostics(capsys, plane, tmp_path, block, state, label):
    command.upgrade(plane.cfg, REVISION)
    sql = (ONE_SHOTS_DIR / FILE).read_text()
    injection = (f"\n    RAISE EXCEPTION USING ERRCODE = '{state}', MESSAGE = '{MARKER}', "
                 f"DETAIL = '{MARKER}', HINT = '{MARKER}';")
    anchor = "DO $$ BEGIN" if block == "guard" else "BEGIN\n    -- Registered tenants"
    assert anchor in sql
    (tmp_path / FILE).write_text(sql.replace(anchor, anchor.split("\n    --", 1)[0] + injection +
                                            ("\n    -- Registered tenants" if block == "census" else ""), 1))
    capsys.readouterr()
    with pytest.raises(psycopg.Error) as raised:
        apply_schema_one_shot(database_url=plane.url, filename=FILE, one_shots_dir=tmp_path)
    assert_fixed_error(raised.value, capsys, state, label)
