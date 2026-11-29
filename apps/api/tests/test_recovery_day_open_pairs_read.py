from __future__ import annotations

import json
import re

from alembic import command
from aiw_scoring.binding_resolution import shipped_pins
import pytest
from sqlalchemy import text

from scripts.build_recovery_day_unit import recovery_day_unit
from app.services.recovery_day_v3 import recovery_day_v3_pins
from tests.library_org_read_fixtures import EMAIL, ROW_VALUE, LibrarySeed
from tests.recovery_day_open_pairs_fixtures import (
    ACCEPTED, FAMILY, FILE, LABELS, PREFIX, REVISION, TENANT, RecoverySeed, expected,
)
from tests.recovery_day_sql_scope import scoped_one_shot_dir, scoped_sql
from tests.rubric_backfill_fixtures import Seed, digests, notices, plane

__all__ = ["plane"]


def open_pairs_notices(capsys, plane):
    with scoped_one_shot_dir(FILE) as directory:
        return notices(capsys, plane, FILE, one_shots_dir=directory)


@pytest.mark.parametrize("revision", ACCEPTED)
def test_scoped_counts_print_only_fixed_labels_and_integers_and_leave_all_rows_unchanged(capsys, plane, revision):
    command.upgrade(plane.cfg, revision)
    with plane.engine.begin() as conn:
        seed = RecoverySeed(conn, TENANT)
        conn.execute(text("UPDATE task_families SET scoring_config = :config WHERE id = :id"),
                     {"id": FAMILY, "config": json.dumps({"version_label": "recovery_day_v1"})})
        ids = []
        for status, age in (("active", "2 hours"), ("submitted", "2 days"), ("scored", "8 days"),
                            ("void", "8 days"), ("stored-status-seed", "2 days")):
            participant, source = seed.participant(status, scored_at=status == "submitted")
            ids.extend((participant, source))
            conn.execute(text("UPDATE sessions SET updated_at = now() - CAST(:age AS interval) WHERE id = :id"),
                         {"id": source, "age": age})
            if status == "stored-status-seed":
                seed.score_record(source)
            if status == "scored":
                seed.participant(None, attempt=2, source=source)
        seed.participant(None)
        seed.participant(preview=True)
        seed.participant(session_preview=True)
        seed.participant(preview=True, session_preview=True)
        seed.participant(attempt=None)
        seed.participant("active", attempt=None)
        for status in ("active", "submitted", "scored", "void", "stored-task2-status"):
            _, source = seed.participant()
            seed.participant(status, attempt=2, source=source, group=seed._id())
        seed.participant(None, attempt=2, preview=True, source=source)
        seed.participant(None, attempt=2)
        seed.participant("active", attempt=2, preview=True, source=source)
        seed.participant("submitted", attempt=2, session_preview=True, source=source)
        orphan = seed.session(TENANT, FAMILY, seed.rubric_id)
    before = digests(plane)
    lines = open_pairs_notices(capsys, plane)
    assert lines == expected((1, 0, 0, 0, 1, 1, 6, 1, 1, 1, 3, 4, 0, 1, 2, 1, 1, 2))
    notice = re.compile(re.escape(PREFIX) + "(?:" + "|".join(map(re.escape, LABELS)) + r") [0-9]+")
    assert all(notice.fullmatch(line) for line in lines)
    assert not any(value in line for value in (ROW_VALUE, EMAIL, TENANT, FAMILY, orphan, *ids) for line in lines)
    assert digests(plane) == before
    with plane.engine.begin() as conn:
        seed.conn = conn
        outside = LibrarySeed(conn, "outside-seed")
        outside.participant()
        outside.participant("active", attempt=2, source=ids[1])
        other = Seed(conn)
        seed.family_id = other.family(TENANT, seed.rubric_id)
        seed.run_id = seed.run("closed")
        _, source = seed.participant("active")
        seed.participant(None, attempt=2, source=source)
        seed.participant("submitted", attempt=2, source=source)
    assert open_pairs_notices(capsys, plane) == lines


@pytest.mark.parametrize("config,values", [
    ({"version_label": "recovery_day_v2"}, (0, 1, 0, 0)),
    ({"version_label": "private-configuration-seed"}, (0, 0, 0, 1)),
    ({"version_label": None}, (0, 0, 0, 1)),
    (recovery_day_unit("recovery_day_v3"), (0, 0, 1, 0)),
    ({"version_label": "recovery_day_v3"}, (0, 0, 0, 1)),
    ({**recovery_day_unit("recovery_day_v3"), "files": {}}, (0, 0, 0, 1)),
])
def test_config_label_is_allowlisted_instead_of_printing_stored_text(capsys, plane, config, values):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        RecoverySeed(conn, TENANT)
        conn.execute(text("UPDATE task_families SET scoring_config = :config WHERE id = :id"),
                     {"id": FAMILY, "config": json.dumps(config)})
    assert open_pairs_notices(capsys, plane) == expected((*values, *(0,) * 14))


def test_missing_family_prints_zero_for_every_count(capsys, plane):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        LibrarySeed(conn, TENANT).participant()
    assert open_pairs_notices(capsys, plane) == expected((0,) * 18, binding=(0, 0, 0))


@pytest.mark.parametrize("reference,values", [
    (shipped_pins("study1"), (1, 0, 0)),
    ({**shipped_pins("study1"), "binding_sha256": recovery_day_v3_pins()["binding_sha256"]}, (0, 1, 0)),
    ({"id": "study1"}, (0, 0, 1)),
    ({**shipped_pins("study1"), "facts_sha256": "0" * 64}, (0, 0, 1)),
    ({**shipped_pins("study1"), "extra": "unrecognised"}, (0, 0, 1)),
    (None, (0, 0, 1)),
], ids=["v1-v2", "v3", "incomplete", "wrong-facts", "extra-key", "null"])
def test_binding_counts_recognize_only_the_full_references_and_change_nothing(capsys, plane, reference, values):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        RecoverySeed(conn, TENANT)
        conn.execute(text("""UPDATE task_families SET scoring_config = '{"version_label":"recovery_day_v2"}'::json,
            flow_config = (flow_config::jsonb || jsonb_build_object('scoring_binding', CAST(:ref AS jsonb)))::json
            WHERE id = :id"""), {"id": FAMILY, "ref": json.dumps(reference)})
    before = digests(plane)
    assert open_pairs_notices(capsys, plane) == expected((0, 1, 0, 0, *(0,) * 14), binding=values)
    assert digests(plane) == before


@pytest.mark.parametrize("task2,scored,opened,unlaunched,launched", [
    (None, 1, 0, 0, 0),
    ("unlaunched", 1, 0, 1, 0),
    ("active", 0, 0, 0, 1),
    ("submitted", 0, 0, 0, 1),
    ("scored", 0, 0, 0, 0),
    ("void", 0, 0, 0, 0),
    ("stored-status-seed", 0, 0, 0, 0),
    ("other_source", 1, 0, 0, 1),
    ("participant_preview", 1, 0, 0, 0),
    ("session_preview", 1, 0, 0, 0),
])
def test_source_link_and_both_preview_markers_match_the_models_between_task_rule(
    capsys, plane, task2, scored, opened, unlaunched, launched
):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        seed = RecoverySeed(conn, TENANT)
        _, source = seed.participant(group=seed._id())
        if task2:
            linked_source = seed.session(TENANT, FAMILY, seed.rubric_id) if task2 == "other_source" else source
            status = None if task2 == "unlaunched" else "active" if task2 in {
                "other_source", "participant_preview", "session_preview"} else task2
            seed.participant(status, attempt=2, source=linked_source, group=seed._id(),
                             preview=task2 == "participant_preview", session_preview=task2 == "session_preview")
    lines = open_pairs_notices(capsys, plane)
    assert lines[9:] == expected((0, 0, 0, 1, 0, 0, 1, 0, 0, scored, opened, scored + opened,
                                 0, scored + opened, 0, 0, unlaunched, launched))[9:]


def test_attempt_index_is_the_model_selector_even_when_the_role_is_inconsistent(capsys, plane):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        seed = RecoverySeed(conn, TENANT)
        participant, _ = seed.participant()
        conn.execute(text("UPDATE assessment_participants SET attempt_role = 'single' WHERE id = :id"),
                     {"id": participant})
    assert open_pairs_notices(capsys, plane) == expected((0, 0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 1, 0, 1, 0, 0, 0, 0))


@pytest.mark.parametrize("case,launchable", [
    ("A_expired_journey_recent_activity", 0),
    ("B_revoked_task1", 0),
    ("C_closed_run", 0),
    ("launchable_without_link", 1),
    ("launchable_with_link", 1),
    ("revoked_task2_link", 0),
    ("revoked_task1_with_live_link", 0),
    ("retired_protocol", 0),
    ("missing_protocol", 0),
])
def test_launchable_count_excludes_inaccessible_pairs_without_changing_existing_counts(capsys, plane, case, launchable):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        seed = RecoverySeed(conn, TENANT)
        conn.execute(text("UPDATE assessment_runs SET status = :status WHERE id = :id"),
                     {"id": seed.run_id, "status": "closed" if case == "C_closed_run" else "active"})
        participant, source = seed.participant()
        conn.execute(text("""UPDATE assessment_participants SET launched_at = now() - CAST(:age AS interval),
            revoked_at = CASE WHEN :revoked THEN now() ELSE NULL END WHERE id = :id"""),
            {"id": participant, "age": "30 hours" if case == "A_expired_journey_recent_activity" else "1 hour",
             "revoked": case in {"B_revoked_task1", "revoked_task1_with_live_link"}})
        flow = {} if case == "missing_protocol" else {
            "scoring_protocol": "moves_v1" if case == "retired_protocol" else "steps_v1"}
        conn.execute(text("""UPDATE sessions SET updated_at = now() - interval '2 hours',
            instrument_snapshot = jsonb_set(instrument_snapshot::jsonb, '{flow_config}', CAST(:flow AS jsonb))
            WHERE id = :id"""), {"id": source, "flow": json.dumps(flow)})
        has_link = case in {"A_expired_journey_recent_activity", "launchable_with_link", "revoked_task2_link",
                            "revoked_task1_with_live_link"}
        if has_link:
            link, _ = seed.participant(None, attempt=2, source=source)
            if case == "revoked_task2_link":
                conn.execute(text("UPDATE assessment_participants SET revoked_at = now() WHERE id = :id"),
                             {"id": link})
    assert open_pairs_notices(capsys, plane) == expected((0, 0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 1, launchable,
                                                   1, 0, 0, int(has_link), 0))


@pytest.mark.parametrize("case", ["no-scores", "matching", "wrong-first-pins", "old-protocol"])
def test_v3_header_post_check_compares_the_first_v3_score_with_deployed_pins(plane, case):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        seed = RecoverySeed(conn, TENANT)
        for index in range(0 if case == "no-scores" else 2):
            _, session = seed.participant()
            seed.score_record(session)
            pins = {**recovery_day_v3_pins(), "engine_sha": "ignored", "model_route": "ignored",
                    "reasoning_effort": "ignored"}
            if case == "wrong-first-pins" and index == 0:
                pins["rubric_sha256"] = "0" * 64
            conn.execute(text("UPDATE sessions SET instrument_snapshot = CAST(:snapshot AS json) WHERE id = :id"),
                         {"id": session, "snapshot": json.dumps({"scoring_unit": recovery_day_unit("recovery_day_v3")})})
            conn.execute(text("""UPDATE score_results SET scoring_protocol = :protocol,
                session_record = CAST(:record AS json), scored_at = now() + :n * interval '1 minute'
                WHERE session_id = :session"""),
                {"session": session, "n": index, "protocol": "legacy" if case == "old-protocol" else "steps_v1",
                 "record": json.dumps({"version_label": "recovery_day_v3", "pins": pins})})
    before = digests(plane)
    script = scoped_sql("recovery-day-unit-v3.sql")
    match = re.search(r"^--   BEGIN READ ONLY;\n(.*?)^--   COMMIT;\n", script, re.S | re.M)
    assert match is not None
    setup, query = "\n".join(line.removeprefix("--   ") for line in match[1].splitlines()).split(";", 1)
    with plane.engine.connect() as conn, conn.begin():
        conn.exec_driver_sql("SET TRANSACTION READ ONLY")
        conn.exec_driver_sql(setup)
        rows = [dict(row) for row in conn.exec_driver_sql(query).mappings()]
    assert rows == ([] if case in {"no-scores", "old-protocol"} else [
        {"unit_scores": 2, "label_after": "recovery_day_v3", "pins_equal": case == "matching"}])
    assert digests(plane) == before
