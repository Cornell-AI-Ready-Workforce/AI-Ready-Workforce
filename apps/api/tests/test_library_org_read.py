"""The library organization read prints counts only and leaves every table unchanged."""
from __future__ import annotations

import re

from alembic import command
import psycopg
import pytest
from tests.job_rollout_fixtures import revision_refusal
from sqlalchemy import text

from tests.library_org_read_fixtures import EMAIL, ROW_VALUE, LibrarySeed
from tests.rubric_backfill_fixtures import digests, notices, plane
from scripts.apply_schema_one_shot import apply_schema_one_shot
from tests.recovery_day_sql_scope import one_shot_test_path

__all__ = ["plane"]
FILE = "library-org-read.sql"
PREFIX = "library-org-read: "
REVISION = "20261202_0001_query_indexes"
ACCEPTED = ("20261111_0001_judge_checkpoints", "20261115_0001_score_promotions", "20261113_0001_call_metrics", REVISION)
STATUSES = ("active", "scored", "submitted", "void", "other")
NOTICE = re.compile(
    r"library-org-read: (?:library organizations|assessment runs|non-preview participants|"
    r"non-preview sessions (?:active|scored|submitted|void|other)|"
    r"between_tasks_(?:scored|open)) [0-9]+"
)


def expected(runs: int, participants: int, sessions: tuple[int, ...], scored: int, opened: int, organizations: int = 1) -> list[str]:
    return [PREFIX + f"library organizations {organizations}", PREFIX + f"assessment runs {runs}", PREFIX + f"non-preview participants {participants}",
            *(PREFIX + f"non-preview sessions {status} {count}"
              for status, count in zip(STATUSES, sessions, strict=True)),
            PREFIX + f"between_tasks_scored {scored}", PREFIX + f"between_tasks_open {opened}"]


@pytest.mark.parametrize("revision", ACCEPTED)
def test_counts_only_library_rows_prints_literals_and_changes_nothing(capsys, plane, revision):
    command.upgrade(plane.cfg, revision)
    with plane.engine.begin() as conn:
        seed = LibrarySeed(conn, "library-seed", library=True)
        seed.run("draft")
        ids = []
        for status in (*STATUSES[:-1], "stored-status-seed"):
            ids.extend(seed.participant(status, attempt=1))
        # Either preview marker excludes a session. Participant counts use the participant marker.
        ids.extend(seed.participant(preview=True, attempt=1))
        ids.extend(seed.participant(session_preview=True, attempt=1))
        ids.extend(seed.participant(preview=True, session_preview=True, attempt=1))
        ids.extend(seed.participant(None, attempt=1))
        # A session with no participant row still counts.
        orphan = seed.session(seed.tenant, seed.family_id, seed.rubric_id)
        conn.execute(text("UPDATE sessions SET status = 'active' WHERE id = :id"), {"id": orphan})
        outside = LibrarySeed(conn, "outside-seed")
        outside.participant()
    before = digests(plane)

    lines = notices(capsys, plane, FILE)

    assert lines == expected(2, 7, (2, 1, 1, 1, 1), 1, 3)
    assert all(NOTICE.fullmatch(line) for line in lines)
    assert not any(value in line for line in lines for value in
                   (ROW_VALUE, EMAIL, "stored-status-seed", seed.tenant, outside.tenant, orphan,
                    *(value for value in ids if value is not None)))
    assert digests(plane) == before


@pytest.mark.parametrize("library", [True, False], ids=["empty_library", "missing_library"])
def test_empty_or_missing_library_prints_zero_for_every_count(capsys, plane, library):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        # A library needs no family or run to exist.
        if library:
            conn.execute(text("""INSERT INTO organizations (id, slug, name, kind, is_scenario_library,
                created_at, updated_at) VALUES ('empty-library', 'empty-library', 'Synthetic', 'employer', true,
                now(), now())"""))
        LibrarySeed(conn, "outside-seed").participant()
    assert notices(capsys, plane, FILE) == expected(0, 0, (0, 0, 0, 0, 0), 0, 0, organizations=int(library))


@pytest.mark.parametrize("filename", [FILE, "recovery-day-open-pairs-read.sql"])
def test_read_only_transaction_rejects_a_write(capsys, plane, tmp_path, filename):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        LibrarySeed(conn, "library-seed", library=True)
    sql = one_shot_test_path(filename).read_text()
    assert "BEGIN;\nSET TRANSACTION READ ONLY;\n" in sql and sql.rstrip().endswith("ROLLBACK;")
    assert "SET LOCAL statement_timeout = '300s';\nSET LOCAL lock_timeout = '5s';" in sql
    # A test copy attempts a real write before the first DO block.
    sql = sql.replace("DO $$ BEGIN", "UPDATE organizations SET name = 'changed';\nDO $$ BEGIN", 1)
    (tmp_path / filename).write_text(sql)
    before = digests(plane)
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        apply_schema_one_shot(database_url=plane.url, filename=filename, one_shots_dir=tmp_path)
    assert "NOTICE" not in capsys.readouterr().out
    assert digests(plane) == before


@pytest.mark.parametrize("filename", [FILE, "recovery-day-open-pairs-read.sql"])
def test_refuses_another_revision_before_any_notice(capsys, plane, filename):
    with pytest.raises(psycopg.Error, match=revision_refusal(ACCEPTED)):
        notices(capsys, plane, filename, one_shots_dir=one_shot_test_path(filename).parent)
    assert "NOTICE" not in capsys.readouterr().out


# This is an internal read-only census. Keep normal scored/open counts and the
# launched-source join; detailed unusual-status/preview combinations are lower priority.
@pytest.mark.parametrize("status,attempt,signal,task2,scored,opened", [
    ("scored", 1, None, None, 1, 0),
    ("active", 1, None, None, 0, 1),
    ("scored", 1, None, "active", 0, 0),
    ("scored", 1, None, "other_source", 1, 0),
])
def test_between_tasks_uses_session_status_and_the_launched_source_link(
    capsys, plane, status, attempt, signal, task2, scored, opened
):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        seed = LibrarySeed(conn, "library-seed", library=True)
        group = seed._id() if task2 == "other_source" else None
        participant_id, source = seed.participant(status, attempt=attempt, group=group,
                                                  scored_at=signal in {"timestamp", "both"})
        assert conn.scalar(text("SELECT attempt_role FROM assessment_participants WHERE id = :id"),
                           {"id": participant_id}) == {None: "single", 1: "baseline_evidence", 2: "final_memo"}[attempt]
        if signal in {"record", "both"}:
            assert source is not None
            seed.score_record(source)
        if task2:
            task2_source = seed.session(seed.tenant, seed.family_id, seed.rubric_id) if task2 == "other_source" else source
            # A missing or changed group must not hide a launched session whose source link matches.
            seed.participant(None if task2 == "unlaunched" else "void" if task2 == "void" else "active",
                             attempt=2, source=task2_source, group=group or seed._id(),
                             preview=task2 == "participant_preview", session_preview=task2 == "session_preview")
    lines = notices(capsys, plane, FILE)
    assert lines[-2:] == [PREFIX + f"between_tasks_scored {scored}", PREFIX + f"between_tasks_open {opened}"]



@pytest.mark.parametrize("filename,prefix", [
    (FILE, PREFIX), ("recovery-day-open-pairs-read.sql", "recovery-day-open-pairs-read: "),
])
def test_every_handler_branch_but_the_refusal_raises_the_fixed_line(filename, prefix):
    sql = one_shot_test_path(filename).read_text()
    assert not [word for word in ("SQLERRM", "PG_EXCEPTION_DETAIL", "PG_EXCEPTION_CONTEXT", "GET STACKED DIAGNOSTICS")
                if word in sql]
    handlers = re.findall(r"\nEXCEPTION\n(.*?)\nEND \$\$;", sql, re.S)
    assert len(handlers) == sql.count("DO $$") == 2
    fixed = re.compile(r"RAISE EXCEPTION USING ERRCODE = (?:'(\w{5})'|SQLSTATE), MESSAGE = '" + re.escape(prefix) +
                       r"failed: SQLSTATE (?:\1 \w+|' \|\| SQLSTATE\s+\|\| ' other); nothing read';")
    named = ["lock_not_available", "query_canceled", "deadlock_detected", "OTHERS"]
    for handler, own in zip(handlers, (["SQLSTATE 'LOR01'"], []), strict=True):
        branches = re.split(r"\n {4}WHEN ", handler)[1:]
        assert [branch.split(" THEN", 1)[0] for branch in branches] == [*own, *named]
        if own:
            assert branches[0].split(" THEN", 1)[1].strip() == "RAISE;"
        for branch in branches[len(own):]:
            assert fixed.fullmatch(branch.split(" THEN", 1)[1].strip()), branch


@pytest.mark.parametrize("timeouts,hold,line", [
    (("1s", "300s"), "sessions", "SQLSTATE 55P03 lock_not_available"),
    (("30s", "1s"), "assessment_participants", "SQLSTATE 57014 query_canceled"),
    (("1s", "300s"), "alembic_version", "SQLSTATE 55P03 lock_not_available"),
])
@pytest.mark.parametrize("filename,prefix", [
    (FILE, PREFIX), ("recovery-day-open-pairs-read.sql", "recovery-day-open-pairs-read: "),
])
def test_a_timeout_prints_one_fixed_line_with_no_row_location_statement_or_value(
    capsys, plane, tmp_path, timeouts, hold, line, filename, prefix
):
    # Shorter timeouts on a copy; production keeps the reviewed 5 s and 300 s.
    sql = one_shot_test_path(filename).read_text()
    sql = sql.replace("lock_timeout = '5s'", f"lock_timeout = '{timeouts[0]}'", 1)
    (tmp_path / filename).write_text(sql.replace("statement_timeout = '300s'", f"statement_timeout = '{timeouts[1]}'", 1))
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        seed = LibrarySeed(conn, "library-seed", library=True)
        participant_id, session_id = seed.participant()
    capsys.readouterr()
    with plane.engine.connect() as holder:
        with holder.begin():
            holder.execute(text(f"LOCK TABLE {hold} IN ACCESS EXCLUSIVE MODE"))
            with pytest.raises(psycopg.Error) as raised:
                apply_schema_one_shot(database_url=plane.url, filename=filename, one_shots_dir=tmp_path)
    error = raised.value
    assert error.diag.message_primary == prefix + f"failed: {line}; nothing read"
    assert re.fullmatch(r"PL/pgSQL function inline_code_block line \d+ at RAISE", error.diag.context)
    assert error.diag.message_detail is None and error.diag.message_hint is None
    output = capsys.readouterr()
    assert output.out == output.err == ""
    shown = " ".join(str(part) for part in (error, error.diag.context, output.out, output.err))
    assert not [word for word in (hold, "SELECT", ROW_VALUE, EMAIL, seed.tenant, participant_id, session_id)
                if word in shown]
