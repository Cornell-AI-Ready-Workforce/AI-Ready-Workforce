"""Q0-Q3 use observed columns, keep missing usage distinct, and never print prompt text."""

from collections import Counter
from datetime import timedelta
import json

from alembic import command
import psycopg
import pytest
from sqlalchemy import text

from diagnostic_census_fixtures import HEAD, MARKER, DiagnosticSeed, assert_private, cell
from latency_census_fixtures import assert_read_only, line
from rubric_backfill_fixtures import digests, notices, plane

__all__ = ["plane"]
FILE = "assistant-cache-census-read.sql"
PREFIX = "assistant-cache-census-read: "


def test_sql_is_one_read_only_transaction():
    assert_read_only(FILE)


def test_cohort_roles_models_cache_states_tenants_and_rollback(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        for tenant in ("tenant_a", "tenant_b"):
            session = seed.session_for(tenant)
            for index, (cached, role) in enumerate(((None, "system"), (0, "user"), (10, MARKER))):
                seed.observed_call(
                    tenant,
                    session,
                    seed.identity(),
                    cached=cached,
                    role=role,
                    model=MARKER if role == MARKER else "gemini/test",
                    at=seed.now + timedelta(milliseconds=index * 50),
                )
            seed.observed_call(tenant, session, seed.identity(), observed=False, at=seed.now - timedelta(days=1))
            seed.observed_call(tenant, session, seed.identity(), at=seed.now - timedelta(days=31))
            seed.observed_call(tenant, session, seed.identity(), purpose=MARKER)
    before = digests(plane)
    lines = notices(capsys, plane, FILE)
    for tenant in ("tenant_a", "tenant_b"):
        assert line(tenant, "selection", "all", "cohort_calls", 4, prefix=PREFIX) in lines
        assert line(tenant, "selection", "all", "included_calls", 3, prefix=PREFIX) in lines
        assert line(tenant, "selection", "all", "excluded_unobserved", 1, prefix=PREFIX) in lines
        for role in ("system", "user", "other"):
            assert line(tenant, "q0_role", role, "calls", 1, prefix=PREFIX) in lines
        for model in ("model_id_served", "upstream_model"):
            assert line(tenant, "q0_model", cell(model, "gemini/test"), "calls", 2, prefix=PREFIX) in lines
            assert line(tenant, "q0_model", cell(model, "other"), "calls", 1, prefix=PREFIX) in lines
        for state in ("null", "zero", "above_zero"):
            assert (
                line(
                    tenant,
                    "q1",
                    "step_0__gt1800" if state == "null" else "step_0__negative",
                    "cache_" + state,
                    1,
                    prefix=PREFIX,
                )
                in lines
            )
    assert digests(plane) == before
    assert_private(lines, PREFIX, seed)


def test_every_gap_boundary_and_both_step_classes(capsys, plane):
    cases = [
        (-0.05, "negative"),
        (0, "lt15"),
        (14.999, "lt15"),
        (15, "15_30"),
        (29.999, "15_30"),
        (30, "30_60"),
        (59.999, "30_60"),
        (60, "60_120"),
        (119.999, "60_120"),
        (120, "120_300"),
        (299.999, "120_300"),
        (300, "300_600"),
        (599.999, "300_600"),
        (600, "600_1800"),
        (1800, "600_1800"),
        (1800.001, "gt1800"),
    ]
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        for step in (0, 1):
            for index, (gap, _) in enumerate(cases):
                tenant = "tenant_a"
                session = seed.session_for(tenant, register=step == index == 0)
                prior = seed.now - timedelta(seconds=3000)
                turn = seed.identity()
                seed.observed_call(tenant, session, turn, at=prior)
                seed.observed_call(
                    tenant,
                    session,
                    seed.identity() if step == 0 else turn,
                    step,
                    at=prior + timedelta(seconds=gap, milliseconds=100),
                    cached=10,
                )
    lines = notices(capsys, plane, FILE)
    expected = Counter(bucket for _, bucket in cases)
    for step in ("step_0", "step_later"):
        for bucket, number in expected.items():
            assert line("tenant_a", "q1", cell(step, bucket), "cache_above_zero", number, prefix=PREFIX) in lines
    assert_private(lines, PREFIX, seed)


def test_histogram_and_latest_previous_step_prompt_ratio(capsys, plane):
    cases = [
        (4095, "1_4095"),
        (4096, "4096_5999"),
        (5999, "4096_5999"),
        (6000, "6000_7999"),
        (7999, "6000_7999"),
        (8000, "8000_11999"),
        (11999, "8000_11999"),
        (12000, "12000_15999"),
        (15999, "12000_15999"),
        (16000, "16000_23999"),
        (23999, "16000_23999"),
        (24000, "24000_plus"),
    ]
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        session = seed.session_for("tenant_a")
        for cached, _ in cases:
            seed.observed_call("tenant_a", session, seed.identity(), cached=cached)
        for _ in range(5):
            turn = seed.identity()
            seed.observed_call("tenant_a", session, turn, prompt=10_000, at=seed.now - timedelta(seconds=3))
            seed.observed_call("tenant_a", session, turn, prompt=20_000, at=seed.now - timedelta(seconds=2))
            seed.observed_call("tenant_a", session, turn, 1, cached=20_000, at=seed.now)
        seed.observed_call("tenant_a", session, seed.identity(), 2, cached=0)
    lines = notices(capsys, plane, FILE)
    for bucket, count in Counter(bucket for _, bucket in cases).items():
        assert line("tenant_a", "q2_hit_size", bucket, "calls", count, prefix=PREFIX) in lines
    assert line("tenant_a", "q2_ratio", "step_later", "cached_to_previous_prompt", 5, [1] * 4, prefix=PREFIX) in lines
    assert line("tenant_a", "q2_ratio", "step_later", "cached_to_previous_prompt_missing", 1, prefix=PREFIX) in lines
    assert_private(lines, PREFIX, seed)


def test_gap_percentiles_do_not_turn_unreported_usage_into_zero(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        for index, cached in enumerate((0, 0, 10, 20, 30, None)):
            session = seed.session_for("tenant_a", register=index == 0)
            seed.observed_call(
                "tenant_a", session, seed.identity(), observed=False, at=seed.now - timedelta(seconds=1.1)
            )
            seed.observed_call("tenant_a", session, seed.identity(), cached=cached)
        seed.observed_call("tenant_a", None, None)
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "q1", "step_0__lt15", "cached_tokens", 5, [10, 26, 28, 30], prefix=PREFIX) in lines
    assert line("tenant_a", "q1", "step_0__lt15", "calls", 6, prefix=PREFIX) in lines
    assert line("tenant_a", "q1", "step_0__lt15", "cache_null", 1, prefix=PREFIX) in lines
    assert line("tenant_a", "q1", "step_0__lt15", "cache_zero", 2, prefix=PREFIX) in lines
    assert line("tenant_a", "q1", "step_0__lt15", "cache_above_zero", 3, prefix=PREFIX) in lines
    assert line("tenant_a", "selection", "all", "excluded_linkage", 1, prefix=PREFIX) in lines
    assert_private(lines, PREFIX, seed)


def test_previous_turn_effect_separates_applied_failed_and_absent_mutations(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        cases = [
            ([("edit", "completed", None)], "applied_mutation"),
            ([("write", "completed", "write_file_invalid")], "only_failed_mutation"),
            ([("edit", "failed", "session_not_found")], "only_failed_mutation"),
            ([], "no_mutation"),
            ([("edit", "completed", "edit_text_not_found"), ("write", "completed", None)], "applied_mutation"),
            ([("write", "requested", None)], "other"),
        ]
        for index, (mutations, effect) in enumerate(cases):
            session = seed.session_for("tenant_a", register=index == 0)
            previous, current = seed.identity(), seed.identity()
            seed.observed_call("tenant_a", session, previous, at=seed.now - timedelta(seconds=3))
            for step, (tool, status, error) in enumerate(mutations):
                seed.invocation(
                    "tenant_a",
                    session,
                    previous,
                    step,
                    tool=tool,
                    status=status,
                    error=error,
                    at=seed.now - timedelta(seconds=2),
                )
            seed.observed_call("tenant_a", session, current, cached=10 if effect == "applied_mutation" else 0)
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "q3", "applied_mutation__lt15", "cache_above_zero", 2, prefix=PREFIX) in lines
    assert line("tenant_a", "q3", "only_failed_mutation__lt15", "cache_zero", 2, prefix=PREFIX) in lines
    assert line("tenant_a", "q3", "no_mutation__lt15", "cache_zero", 1, prefix=PREFIX) in lines
    assert line("tenant_a", "q3", "other__lt15", "cache_zero", 1, prefix=PREFIX) in lines
    assert_private(lines, PREFIX, seed)


def test_unrelated_null_escape_in_mutation_result_is_unknown_and_counted(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        session = seed.session_for("tenant_a")
        previous = seed.identity()
        seed.observed_call("tenant_a", session, previous, at=seed.now - timedelta(seconds=3))
        seed.invocation(
            "tenant_a",
            session,
            previous,
            0,
            result={"status": "applied", "unrelated": MARKER + "\x00"},
            at=seed.now - timedelta(seconds=2),
        )
        seed.observed_call("tenant_a", session, seed.identity(), cached=0)
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "selection", "all", "mutation_result_invalid", 1, prefix=PREFIX) in lines
    assert line("tenant_a", "q3", "other__lt15", "cache_zero", 1, prefix=PREFIX) in lines
    assert_private(lines, PREFIX, seed)


def test_invalid_prompt_json_and_missing_roles_are_counted_without_content(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        session = seed.session_for("tenant_a")
        call = seed.observed_call("tenant_a", session, seed.identity(), model=MARKER)
        params = {"prompt_messages": [{"role": "system"}], "unrelated": MARKER + "\x00"}
        conn.execute(
            text("UPDATE llm_call_records SET request_params=CAST(:params AS json) WHERE id=:id"),
            {"params": json.dumps(params), "id": call},
        )
        seed.observed_call("tenant_a", session, seed.identity(), params={"messages": [{"role": "system"}]})
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "selection", "all", "params_invalid", 1, prefix=PREFIX) in lines
    assert line("tenant_a", "q0_role", "other", "calls", 1, prefix=PREFIX) in lines
    assert line("tenant_a", "q0_role", "missing", "calls", 1, prefix=PREFIX) in lines
    assert_private(lines, PREFIX, seed)


def test_other_heads_are_refused_before_any_notice(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    for versions in (
        [],
        ["wrong"],
        ["20261111_0001_judge_checkpoints"],
        ["20261115_0001_score_promotions"],
        [HEAD, "wrong"],
    ):
        with plane.engine.begin() as conn:
            conn.execute(text("DELETE FROM alembic_version"))
            for revision in versions:
                conn.execute(text("INSERT INTO alembic_version (version_num) VALUES (:v)"), {"v": revision})
        with pytest.raises(psycopg.Error, match=HEAD) as raised:
            notices(capsys, plane, FILE)
        assert raised.value.sqlstate == "ACR01"
        assert "NOTICE" not in capsys.readouterr().out
