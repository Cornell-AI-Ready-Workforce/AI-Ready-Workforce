"""Assistant census: production tool receipts, safe NOTICEs, arithmetic and refusal gates."""

import json
from types import SimpleNamespace
from uuid import UUID

from alembic import command
import psycopg
import pytest
from tests.job_rollout_fixtures import revision_refusal
from sqlalchemy import text

from tests.latency_census_fixtures import (
    ACCEPTED,
    HEAD,
    PREFIX,
    SECRET,
    LatencySeed,
    assert_read_only,
    assert_safe_output,
    bind_tool_writer,
    compare_rls_roles,
    line,
    seed_metrics,
)
from tests.rubric_backfill_fixtures import digests, notices, plane

__all__ = ["plane"]
FILE = "latency-census-read.sql"


def assert_metrics(lines):
    for tenant, number in (("tenant_a", 5), ("tenant_b", 4)):
        values = lambda value: [value] * 4 if number >= 5 else None
        assert line(tenant, "assistant_turn", "all", "turns", number) in lines
        assert line(tenant, "assistant_turn", "all", "model_steps", number, values(3)) in lines
        assert line(tenant, "assistant_turn", "all", "call_latency_ms", number, values(400)) in lines
        assert line(tenant, "assistant_call", "tool_write", "latency_ms", number * 2, [100] * 4) in lines
        for metric in ("prompt_tokens", "completion_tokens"):
            assert line(tenant, "assistant_call", "tool_write", metric, number * 2, [20] * 4) in lines
        assert (
            line(tenant, "assistant_call", "tool_no_tool", "completion_tokens_per_second", number, values(200)) in lines
        )
        assert line(tenant, "assistant_call", "tool_write", "reasoning_tokens", number * 2, [3] * 4) in lines
        assert line(tenant, "assistant_call", "tool_write", "cached_tokens", number * 2, [7] * 4) in lines
        for metric in ("body_present", "usage_parsed", "cached_field_present"):
            assert line(tenant, "assistant_call", "tool_write", metric, number * 2) in lines
        assert line(tenant, "assistant_finish", "stop", "calls", number * 3) in lines
        assert line(tenant, "mutation_turn", "all", "multiple", number) in lines
        assert line(tenant, "mutation_turn", "all", "failed_before_last", number) in lines
        assert line(tenant, "tool_outcome", "write_recovered_error_write_file_invalid", "invocations", number) in lines
    # Stored JSON bytes, not character count or extracted argument text.
    size = len(json.dumps({"text": SECRET + "é"}, ensure_ascii=False).encode("utf-8"))
    assert line("tenant_a", "tool_arguments", "write", "bytes", 10, [size] * 4) in lines


@pytest.mark.parametrize("revision", ACCEPTED)
def test_metrics_window_tenancy_content_and_rollback(capsys, plane, revision):
    command.upgrade(plane.cfg, revision)
    with plane.engine.begin() as conn:
        seed = seed_metrics(conn)
    before = digests(plane)
    lines = notices(capsys, plane, FILE)
    assert_metrics(lines)
    assert_safe_output(lines, PREFIX, seed)
    assert digests(plane) == before


def test_forced_rls_role_matches_superuser(plane):
    command.upgrade(plane.cfg, HEAD)
    lines, seed = compare_rls_roles(plane, FILE, ("llm_call_records", "candidate_workspace_tool_invocations"))
    assert_metrics(lines)
    assert_safe_output(lines, PREFIX, seed)


def test_compile_error_receipt_counts_as_failed_before_the_last_mutation(capsys, plane, monkeypatch):
    from app.services.assistant_changeset_errors import changeset_compile_error_result
    from app.services.candidate_workspace_tool_invocations import complete_tool_invocation

    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        bind_tool_writer(monkeypatch, conn)
        for _ in range(5):
            turn = seed.identity()
            invocation = seed.tool("tenant_a", session, turn, 0, name="patch", status="requested")
            # complete_mutation_compile_error builds this result, then calls this same receipt writer.
            receipt = complete_tool_invocation(
                invocation,
                result=changeset_compile_error_result(
                    tool_name="patch", error_code="patch_hunk_invalid", error_detail=SECRET
                ),
            )
            assert receipt["status"] == "completed" and receipt["error_code"] is None
            assert receipt["result"]["ok"] is False
            last = seed.tool("tenant_a", session, turn, 1, name="patch")
            seed.call("tenant_a", session, turn=turn, tool=invocation)
            seed.call("tenant_a", session, turn=turn, tool=last)
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "mutation_turn", "all", "failed_before_last", 5) in lines
    assert line("tenant_a", "tool_outcome", "patch_recovered_error_patch_hunk_invalid", "invocations", 5) in lines
    assert line("tenant_a", "tool_outcome", "patch_completed_none", "invocations", 5) in lines
    assert_safe_output(lines, PREFIX, seed)


@pytest.mark.parametrize(
    "tool,error_code",
    [
        ("read", "artifact_not_visible"),
        ("read", "source_not_attached"),
        ("glob", "glob_pattern_invalid"),
        ("grep", "grep_query_invalid"),
        ("shell", "shell_command_invalid"),
    ],
)
def test_recoverable_tools_use_the_result_error_code(capsys, plane, monkeypatch, tool, error_code):
    from app.services.ai_assistant_tools import AssistantToolError, ai_assistant_host
    from app.services.candidate_workspace_turn.tools import _requested_row_executor

    def reject(**_):
        raise AssistantToolError(error_code + ":" + SECRET)

    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        bind_tool_writer(monkeypatch, conn)
        monkeypatch.setattr(ai_assistant_host, "handle_tool_call", reject)
        invocation = seed.tool("tenant_a", session, seed.identity(), 0, name=tool, status="requested")
        row = (
            conn.execute(
                text("SELECT * FROM candidate_workspace_tool_invocations WHERE invocation_id = :id"),
                {"id": invocation},
            )
            .mappings()
            .one()
        )
        execute = _requested_row_executor(
            append_requested_event=lambda _: None,
            assistant_persona=None,
            attached_source_ids=frozenset(),
            check_cancelled=lambda: None,
            execute_mutation_row=lambda _: pytest.fail("a read or shell tool cannot execute a mutation"),
            prepared=SimpleNamespace(),
            session_id=UUID(session),
        )
        receipt = execute(dict(row))
        assert receipt["status"] == "completed" and receipt["error_code"] is None
        assert receipt["result"]["ok"] is False and receipt["result"]["error_code"] == error_code
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "tool_outcome", f"{tool}_recovered_error_{error_code}", "invocations", 1) in lines
    assert_safe_output(lines, PREFIX, seed)


def test_bad_json_and_missing_keys_are_counted_without_content(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        for body in (
            "",
            SECRET,
            '{"text":"' + SECRET + '\\u0000"}',
            '{"usage":1e1000000}',
            '{"usage":{}}',
            '{"usage":{"completion_tokens_details":{"reasoning_tokens":"' + SECRET + '"}}}',
        ):
            seed.call("tenant_a", session, turn=seed.identity(), body=body)
        turn = seed.identity()
        tool = seed.tool("tenant_a", session, turn, 0, name=SECRET, status="failed", error=SECRET)
        seed.call("tenant_a", session, turn=turn, tool=tool, finish=SECRET)
        for error in (SECRET, SECRET + "\x00"):
            seed.tool(
                "tenant_a",
                session,
                seed.identity(),
                0,
                name="read",
                result={"ok": False, "error_code": error, "message": SECRET},
            )
    lines = notices(capsys, plane, FILE)
    for metric, n in (
        ("calls", 6),
        ("body_present", 5),
        ("body_invalid", 3),
        ("usage_parsed", 2),
        ("cached_field_present", 0),
        ("cached_field_null", 0),
        ("reasoning_tokens_missing", 6),
        ("cached_tokens_missing", 6),
    ):
        assert line("tenant_a", "assistant_call", "tool_no_tool", metric, n) in lines
    assert line("tenant_a", "tool_outcome", "other_failed_other", "invocations", 1) in lines
    assert line("tenant_a", "tool_outcome", "read_recovered_error_other", "invocations", 1) in lines
    assert line("tenant_a", "tool_outcome", "read_completed_other", "invocations", 1) in lines
    assert line("tenant_a", "tool", "read", "invocations", 2) in lines
    assert line("tenant_a", "tool", "read", "result_invalid", 1) in lines
    assert_safe_output(lines, PREFIX, seed)


@pytest.mark.parametrize("unrelated_first", (True, False))
def test_tool_result_with_unrelated_null_escape_is_counted_invalid(capsys, plane, unrelated_first):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        fields = [("ok", False), ("error_code", "artifact_not_visible")]
        unrelated = ("file_text", SECRET + "\x00")
        result = dict([unrelated, *fields] if unrelated_first else [*fields, unrelated])
        seed.tool("tenant_a", session, seed.identity(), 0, name="read", result=result)
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "tool", "read", "result_invalid", 1) in lines
    # No result key is trusted when an unrelated string invalidates the document.
    assert line("tenant_a", "tool_outcome", "read_completed_other", "invocations", 1) in lines
    assert_safe_output(lines, PREFIX, seed)


def test_arguments_with_unrelated_null_escape_are_measured_without_parsing(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    encoded = json.dumps({"path": "file", "unrelated": SECRET + "\x00"}, ensure_ascii=False)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        for _ in range(5):
            invocation = seed.tool("tenant_a", session, seed.identity(), 0)
            conn.execute(
                text(
                    "UPDATE candidate_workspace_tool_invocations SET arguments = CAST(:args AS json) "
                    "WHERE invocation_id = :id"
                ),
                {"args": encoded, "id": invocation},
            )
    lines = notices(capsys, plane, FILE)
    size = len(encoded.encode("utf-8"))
    assert line("tenant_a", "tool_arguments", "write", "bytes", 5, [size] * 4) in lines
    assert line("tenant_a", "tool", "write", "result_invalid", 0) in lines
    assert_safe_output(lines, PREFIX, seed)


def test_response_body_with_unrelated_null_escape_is_counted_invalid(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        body = {
            "usage": {
                "completion_tokens_details": {"reasoning_tokens": 3},
                "prompt_tokens_details": {"cached_tokens": 7},
            },
            "unrelated": SECRET + "\x00",
        }
        seed.call("tenant_a", session, turn=seed.identity(), body=json.dumps(body))
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "assistant_call", "tool_no_tool", "body_invalid", 1) in lines
    assert line("tenant_a", "assistant_call", "tool_no_tool", "usage_parsed", 0) in lines
    for field in ("reasoning_tokens", "cached_tokens"):
        assert line("tenant_a", "assistant_call", "tool_no_tool", field + "_missing", 1) in lines
    assert_safe_output(lines, PREFIX, seed)


def test_reasoning_zero_count_excludes_missing_null_and_other_types(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        for details in (
            {},
            {"reasoning_tokens": None},
            {"reasoning_tokens": 0},
            {"reasoning_tokens": 0.0},
            {"reasoning_tokens": 3},
            {"reasoning_tokens": False},
            {"reasoning_tokens": "0"},
        ):
            seed.call(
                "tenant_a",
                session,
                turn=seed.identity(),
                body=json.dumps({"text": SECRET, "usage": {"completion_tokens_details": details}}),
            )
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "assistant_call", "tool_no_tool", "calls", 7) in lines
    assert line("tenant_a", "assistant_call", "tool_no_tool", "reasoning_tokens_zero", 2) in lines
    assert_safe_output(lines, PREFIX, seed)


def test_cached_presence_distinguishes_numbers_null_and_other_types(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        for details in (
            {},
            {"cached_tokens": None},
            {"cached_tokens": 0},
            {"cached_tokens": 7},
            {"cached_tokens": True},
            {"cached_tokens": "7"},
        ):
            seed.call(
                "tenant_a",
                session,
                turn=seed.identity(),
                body=json.dumps({"text": SECRET, "usage": {"prompt_tokens_details": details}}),
            )
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "assistant_call", "tool_no_tool", "cached_field_present", 2) in lines
    assert line("tenant_a", "assistant_call", "tool_no_tool", "cached_field_null", 1) in lines
    assert line("tenant_a", "assistant_call", "tool_no_tool", "cached_tokens", 2) in lines
    assert line("tenant_a", "assistant_call", "tool_no_tool", "cached_tokens_missing", 4) in lines
    assert_safe_output(lines, PREFIX, seed)


@pytest.mark.parametrize(
    "details,field",
    [("completion_tokens_details", "reasoning_tokens"), ("prompt_tokens_details", "cached_tokens")],
)
def test_untrusted_usage_strings_stay_missing(capsys, plane, details, field):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        seed.call(
            "tenant_a",
            session,
            turn=seed.identity(),
            body=json.dumps({"usage": {details: {field: SECRET + "\x00"}}}),
        )
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "assistant_call", "tool_no_tool", field, 0) in lines
    assert line("tenant_a", "assistant_call", "tool_no_tool", field + "_missing", 1) in lines
    assert_safe_output(lines, PREFIX, seed)


def test_percentiles_zero_latency_and_terminal_mutation_failures(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        session = seed.session_for("tenant_a")
        for i in range(1, 6):
            seed.call("tenant_a", session, turn=seed.identity(), latency=i * 100, tokens=i * 10)
        seed.call("tenant_a", session, turn=seed.identity(), latency=0)
        for name in ("edit", "patch"):
            turn = seed.identity()
            seed.tool("tenant_a", session, turn, 0, name=name, status="failed", error="stale_base_revision")
        # A terminal failure ends the mutation sequence. It must not count as an earlier failed mutation.
        seed.tool("tenant_a", session, seed.identity(), 0, status="failed", error="stale_base_revision")
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "assistant_call", "tool_no_tool", "latency_ms", 6, [250, 450, 475, 500]) in lines
    assert line("tenant_a", "assistant_call", "tool_no_tool", "completion_tokens_per_second", 5, [100] * 4) in lines
    assert line("tenant_a", "assistant_call", "tool_no_tool", "completion_tokens_per_second_missing", 1) in lines
    assert line("tenant_a", "mutation_turn", "all", "multiple", 0) in lines
    assert line("tenant_a", "mutation_turn", "all", "failed_before_last", 0) in lines
    assert line("tenant_a", "tool_outcome", "write_failed_stale_base_revision", "invocations", 1) in lines
    for name in ("edit", "patch"):
        assert line("tenant_a", "tool_arguments", name, "bytes", 1) in lines
    assert_safe_output(lines, PREFIX, seed)


def test_tool_link_cannot_read_another_tenant(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        first, second = seed.session_for("tenant_a"), seed.session_for("tenant_b")
        turn = seed.identity()
        tool = seed.tool("tenant_a", first, turn, 0)
        seed.call("tenant_b", second, turn=turn, tool=tool)
        for _ in range(5):
            turn = seed.identity()
            for _ in range(2):
                seed.call("tenant_a", first, turn=turn, step=0)
    lines = notices(capsys, plane, FILE)
    assert line("tenant_a", "tool", "write", "invocations", 1) in lines
    assert line("tenant_b", "assistant_call", "tool_unlinked_tool", "calls", 1) in lines
    assert line("tenant_a", "assistant_turn", "all", "model_steps", 5, [1] * 4) in lines
    assert line("tenant_a", "assistant_turn", "all", "model_calls", 5, [2] * 4) in lines
    assert not any("tenant=tenant_b section=tool " in value for value in lines)
    assert_safe_output(lines, PREFIX, seed)


def test_unprintable_tenant_and_free_text_names_never_reach_notices(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        tenant = "tenant @" + SECRET
        session = seed.session_for(tenant)
        turn = seed.identity()
        tool = seed.tool(tenant, session, turn, 0, name=SECRET, status="failed", error=SECRET)
        seed.call(tenant, session, turn=turn, tool=tool, purpose=SECRET, dimension=SECRET, finish=SECRET)
    lines = notices(capsys, plane, FILE)
    assert line("unprintable", "assistant_finish", "other", "calls", 1) in lines
    assert line("unprintable", "tool_outcome", "other_failed_other", "invocations", 1) in lines
    assert_safe_output(lines, PREFIX, seed)


@pytest.mark.parametrize(
    "schema_change",
    (
        "ALTER TABLE llm_call_records DROP COLUMN raw_response_body",
        "ALTER TABLE candidate_workspace_tool_invocations DROP COLUMN result",
    ),
)
def test_missing_schema_has_a_fixed_error(capsys, plane, schema_change):
    command.upgrade(plane.cfg, HEAD)
    with plane.engine.begin() as conn:
        conn.exec_driver_sql(schema_change)
    with pytest.raises(psycopg.Error) as raised:
        notices(capsys, plane, FILE)
    assert raised.value.diag.message_primary == "latency-census-read: required schema missing"
    assert SECRET not in str(raised.value)


def test_wrong_revision_stops_before_notices(capsys, plane):
    message = revision_refusal(ACCEPTED)
    with pytest.raises(psycopg.Error, match=message):
        notices(capsys, plane, FILE)
    assert "NOTICE" not in capsys.readouterr().out


def test_sql_is_one_read_only_transaction():
    assert_read_only(FILE)
