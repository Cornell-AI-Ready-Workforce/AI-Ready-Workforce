"""Scoring census: grouped joins, first claims, content safety and independent refusal gates."""

from datetime import timedelta
from functools import partial
import json

from alembic import command
import psycopg
import pytest
from tests.job_rollout_fixtures import revision_refusal

from latency_census_fixtures import (
    ACCEPTED,
    HEAD,
    SCORING_PREFIX,
    SECRET,
    LatencySeed,
    assert_read_only,
    assert_safe_output,
    compare_rls_roles,
    line as census_line,
    seed_metrics,
)
from rubric_backfill_fixtures import digests, notices, plane

__all__ = ["plane"]
FILE = "scoring-latency-census-read.sql"
line = partial(census_line, prefix=SCORING_PREFIX)


def assert_metrics(lines):
    for tenant, number in (("tenant_a", 5), ("tenant_b", 4)):
        assert not any(f"tenant={tenant} " in row and "steps_cards_review" in row for row in lines)
        values = lambda value: [value] * 4 if number >= 5 else None
        for purpose, count in (("steps_judge", 5), ("steps_cards", 4)):
            assert line(tenant, "scorer_call", purpose + "_diligence", "latency_ms", number * count, [100] * 4) in lines
            for metric in ("prompt_tokens", "completion_tokens"):
                assert line(tenant, "scorer_call", purpose + "_diligence", metric, number * count, [20] * 4) in lines
            assert (
                line(tenant, "scorer_call", purpose + "_diligence", "reasoning_tokens", number * count, [9] * 4)
                in lines
            )
            assert line(tenant, "scorer_run", purpose, "calls", number, values(count)) in lines
            assert line(tenant, "scorer_run", purpose, "over_four_calls", number if count > 4 else 0) in lines
            assert line(tenant, "scorer_http", purpose + "_200", "calls", number * count) in lines
        assert line(tenant, "score_job", "all", "attempts", number + 1, [2] * 4) in lines
        assert line(tenant, "score_attempt", "all", "queue_wait_first_claim_ms", number, values(2000)) in lines
        assert line(tenant, "score_attempt", "all", "queue_wait_retry_unavailable", number) in lines
        assert line(tenant, "score_attempt", "all", "duration_ms", number * 2, [1000] * 4) in lines
        assert line(tenant, "feedback_reply", "delivered", "queue_wait_ms", number, values(300)) in lines
        assert line(tenant, "feedback_reply", "delivered", "model_ms", number, values(400)) in lines
        assert line(tenant, "feedback_reply", "delivered", "model_calls", number, values(3)) in lines


@pytest.mark.parametrize("revision", ACCEPTED)
def test_metrics_window_tenancy_content_and_rollback(capsys, plane, revision):
    command.upgrade(plane.cfg, revision)
    with plane.engine.begin() as conn:
        seed = seed_metrics(conn)
    before = digests(plane)
    lines = notices(capsys, plane, FILE)
    assert_metrics(lines)
    assert_safe_output(lines, SCORING_PREFIX, seed)
    assert digests(plane) == before


def test_forced_rls_role_matches_superuser(plane):
    command.upgrade(plane.cfg, HEAD)
    lines, seed = compare_rls_roles(plane, FILE, ("llm_call_records", "job_runs", "job_attempts", "event_logs"))
    assert_metrics(lines)
    assert_safe_output(lines, SCORING_PREFIX, seed)


def test_writer_and_review_retries_have_independent_run_counts_under_forced_rls(plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("batch")
        for index in range(5):
            run = seed.score_run("batch", session)
            call = partial(seed.call, "batch", session, purpose="steps_cards", score_run=run)
            if index == 0:
                call(dimension="diligence", params={"http_status": 429})
            for dimension in ("delegation", "description", "discernment", "diligence"):
                call(dimension=dimension, params={"http_status": 200})
            if index == 1:
                call(dimension="review", latency=700, params={"http_status": 503})
            call(dimension="review", latency=700, params={"http_status": 200})
    lines, legacy = compare_rls_roles(plane, FILE, ("llm_call_records",))
    assert_metrics(lines)
    assert line("batch", "scorer_run", "steps_cards", "over_four_calls", 1) in lines
    assert line("batch", "scorer_run", "steps_cards", "calls", 5, [4, 4.6, 4.8, 5]) in lines
    assert line("batch", "scorer_run", "steps_cards_review", "over_one_call", 1) in lines
    assert line("batch", "scorer_run", "steps_cards_review", "calls", 5, [1, 1.6, 1.8, 2]) in lines
    assert not any("group=steps_cards_review metric=over_four_calls" in row for row in lines)
    assert line("batch", "scorer_call", "steps_cards_review", "latency_ms", 6, [700] * 4) in lines
    for status, count in ((200, 25), (429, 1), (503, 1)):
        assert line("batch", "scorer_http", f"steps_cards_{status}", "calls", count) in lines
    assert_safe_output(lines, SCORING_PREFIX, seed)
    assert_safe_output(lines, SCORING_PREFIX, legacy)


def test_only_card_reviews_split_from_other_and_unlinked_calls_never_create_runs(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        run = seed.score_run("tenant_a", session)
        call = partial(seed.call, "tenant_a", session, params={"http_status": 200})
        call(purpose="steps_judge", dimension="review", score_run=run)
        call(purpose="steps_cards", dimension="review_extra", score_run=run)
        call(purpose="steps_cards", dimension=None, score_run=run)
        call(purpose="steps_cards", dimension="review")
    lines = notices(capsys, plane, FILE)
    for group in ("steps_judge_other", "steps_cards_other", "steps_cards_none", "steps_cards_review"):
        assert line("tenant_a", "scorer_call", group, "calls", 1) in lines
    assert line("tenant_a", "scorer_call", "steps_cards_review", "score_run_missing", 1) in lines
    assert line("tenant_a", "scorer_http", "steps_cards_200", "calls", 3) in lines
    assert not any("section=scorer_run group=steps_cards_review " in row for row in lines)
    assert_safe_output(lines, SCORING_PREFIX, seed)


@pytest.mark.parametrize('card_resends', [False, True])
def test_model_less_scorer_failures_are_logged_but_not_stored(monkeypatch, caplog, card_resends):
    from app.services import steps_scoring
    from test_steps_stream_support import CONTEXT, HEAD, Route, body

    caplog.set_level("INFO", logger="aiw.llm")
    unavailable = [(0, b"HTTP/1.1 503 Unavailable\r\nContent-Length: 0\r\n\r\n")]
    route = Route([(31, HEAD)], [(121, HEAD)], unavailable) if card_resends else Route(unavailable)
    transport = route.transport()
    transport.send(body('feedback_assistant_cards') if card_resends else body())
    assert all(record.model_served is None for record in transport.records())
    stored = []
    monkeypatch.setattr(steps_scoring, "record_llm_call", lambda **kwargs: stored.append(kwargs))
    steps_scoring._record_calls(CONTEXT, transport, "high", [])
    assert stored == []
    logged = [json.loads(row.message) for row in caplog.records if '"event": "steps_judge_call"' in row.message]
    assert len(logged) == (3 if card_resends else 1) and logged[-1]["status"] == 503
    assert [row['resend'] for row in logged] == ([0, 1, 2] if card_resends else [0])


def test_grouped_counts_preserve_zeroes_and_feedback_session_links(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        other_session = seed.session_for("tenant_a", register=False)
        for count in range(5):
            seed.job("tenant_a", attempts=count)
            reply = seed.identity()
            for _ in range(count):
                seed.call("tenant_a", session, purpose="feedback_assistant_chat", job=reply)
            # Same reply id, different session: a grouped join must not add these calls to this reply.
            for _ in range(6):
                seed.call("tenant_a", other_session, purpose="feedback_tip_repair", job=reply)
            seed.reply("tenant_a", session, {"message_id": reply, "queue_wait_ms": 3, "model_ms": 4})
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "score_job", "all", "attempts", 5, [2, 3.6, 3.8, 4]) in lines
    assert line("tenant_a", "feedback_reply", "delivered", "model_calls", 5, [2, 3.6, 3.8, 4]) in lines
    assert_safe_output(lines, SCORING_PREFIX, seed)


def test_first_claim_uses_earliest_attempt_one_before_window_filter(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        seed.org("tenant_a")
        for _ in range(5):
            job = seed.job("tenant_a", age=2)
            seed.attempt("tenant_a", job, 1, seed.now - timedelta(days=1))
        # The real first claim is outside the window. A later reset-to-one is not a new first claim.
        old_job = seed.job("tenant_a", age=31)
        seed.attempt("tenant_a", old_job, 1, seed.now - timedelta(seconds=1))
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "score_attempt", "all", "queue_wait_first_claim_ms", 5, [2000] * 4) in lines
    assert line("tenant_a", "score_job", "all", "attempts", 5, [2] * 4) in lines
    assert_safe_output(lines, SCORING_PREFIX, seed)


def test_bad_json_and_missing_reply_links_are_counted_without_content(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        seed.call(
            "tenant_a",
            session,
            purpose="steps_judge",
            dimension=SECRET,
            params={"http_status": SECRET, "reasoning_tokens": True},
            body=SECRET,
        )
        seed.call("tenant_a", session, purpose="steps_judge", params={"text": SECRET + "\x00"}, body=SECRET)
        for payload in (
            {},
            {"queue_wait_ms": SECRET, "model_ms": -1},
            '{"text":"' + SECRET + '\\u0000"}',
            {"message_id": SECRET},
            [],
        ):
            seed.reply("tenant_a", session, payload, failed=True)
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "feedback_reply", "failed", "payload_invalid", 1) in lines
    assert line("tenant_a", "feedback_reply", "failed", "payload_not_object", 1) in lines
    assert line("tenant_a", "feedback_reply", "failed", "queue_wait_ms_missing", 5) in lines
    assert line("tenant_a", "feedback_reply", "failed", "model_calls_missing", 5) in lines
    assert line("tenant_a", "scorer_http", "steps_judge_missing", "calls", 2) in lines
    assert line("tenant_a", "scorer_call", "steps_judge_none", "params_invalid", 1) in lines
    assert line("tenant_a", "scorer_call", "steps_judge_other", "reasoning_tokens_missing", 1) in lines
    assert_safe_output(lines, SCORING_PREFIX, seed)


@pytest.mark.parametrize("field", ("message_id", "http_status", "reasoning_tokens", "queue_wait_ms", "model_ms"))
def test_untrusted_json_strings_never_abort_the_read(capsys, plane, field):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        params = {"http_status": 200, "reasoning_tokens": 9}
        reply = {"message_id": seed.identity(), "queue_wait_ms": 3, "model_ms": 4}
        target = params if field in params else reply
        target[field] = SECRET + "\x00"
        seed.call("tenant_a", session, purpose="steps_judge", params=params)
        seed.reply("tenant_a", session, reply)
    lines = notices(capsys, plane, FILE)
    if field == "http_status":
        assert line("tenant_a", "scorer_http", "steps_judge_missing", "calls", 1) in lines
    elif field == "reasoning_tokens":
        assert line("tenant_a", "scorer_call", "steps_judge_none", "reasoning_tokens_missing", 1) in lines
    else:
        metric = "model_calls" if field == "message_id" else field
        assert line("tenant_a", "feedback_reply", "delivered", metric + "_missing", 1) in lines
    assert_safe_output(lines, SCORING_PREFIX, seed)


@pytest.mark.parametrize("column", ("request_params", "payload"))
def test_json_column_with_unrelated_null_escape_is_counted_invalid(capsys, plane, column):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        params = {"http_status": 200, "reasoning_tokens": 9}
        payload = {"message_id": seed.identity(), "queue_wait_ms": 3, "model_ms": 4}
        target = params if column == "request_params" else payload
        target["unrelated"] = SECRET + "\x00"
        seed.call("tenant_a", session, purpose="steps_judge", params=params)
        seed.reply("tenant_a", session, payload)
    lines = notices(capsys, plane, FILE)
    if column == "request_params":
        assert line("tenant_a", "scorer_call", "steps_judge_none", "params_invalid", 1) in lines
        assert line("tenant_a", "scorer_call", "steps_judge_none", "reasoning_tokens_missing", 1) in lines
        assert line("tenant_a", "scorer_http", "steps_judge_missing", "calls", 1) in lines
    else:
        assert line("tenant_a", "feedback_reply", "delivered", "payload_invalid", 1) in lines
        for field in ("queue_wait_ms", "model_ms", "model_calls"):
            assert line("tenant_a", "feedback_reply", "delivered", field + "_missing", 1) in lines
    assert_safe_output(lines, SCORING_PREFIX, seed)


def test_unprintable_tenant_and_dimension_never_reach_notices(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        tenant = "tenant @" + SECRET
        session = seed.session_for(tenant)
        seed.call(tenant, session, purpose="steps_judge", dimension=SECRET, params={"http_status": 200})
        seed.call(tenant, session, purpose=SECRET, dimension=SECRET)
        seed.reply(tenant, session, {"message_id": SECRET})
    lines = notices(capsys, plane, FILE)
    assert line("unprintable", "scorer_call", "steps_judge_other", "calls", 1) in lines
    assert line("unprintable", "scorer_http", "steps_judge_200", "calls", 1) in lines
    assert_safe_output(lines, SCORING_PREFIX, seed)


@pytest.mark.parametrize("schema_change", ("DROP TABLE event_logs", "ALTER TABLE job_attempts DROP COLUMN started_at"))
def test_missing_schema_has_a_fixed_error(capsys, plane, schema_change):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        conn.exec_driver_sql(schema_change)
    with pytest.raises(psycopg.Error) as raised:
        notices(capsys, plane, FILE)
    assert raised.value.diag.message_primary == "scoring-latency-census-read: required schema missing"
    assert SECRET not in str(raised.value)


def test_wrong_revision_stops_before_notices(capsys, plane):
    message = revision_refusal(ACCEPTED)
    with pytest.raises(psycopg.Error, match=message):
        notices(capsys, plane, FILE)
    assert "NOTICE" not in capsys.readouterr().out


def test_sql_is_one_read_only_transaction():
    assert_read_only(FILE)
