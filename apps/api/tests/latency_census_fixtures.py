"""Seed rows and expected NOTICE formatting for the latency census tests."""

from datetime import datetime, timedelta
import json
import re
from uuid import uuid4

from sqlalchemy import text

from app.services.assistant_changeset_errors import changeset_compile_error_result
from tests.rubric_backfill_fixtures import Seed
from scripts.apply_schema_one_shot import ONE_SHOTS_DIR

SECRET = "census_secret"
PREFIX = "latency-census-read: "
SCORING_PREFIX = "scoring-latency-census-read: "
HEAD = "20261202_0001_query_indexes"
ACCEPTED = ("20261111_0001_judge_checkpoints", "20261115_0001_score_promotions", "20261113_0001_call_metrics", HEAD)


class LatencySeed(Seed):
    def __init__(self, conn):
        super().__init__(conn)
        self.now -= timedelta(minutes=5)
        self.ids = []
        self.steps = {}

    def identity(self):
        value = self._id()
        self.ids.append(value)
        return value

    def session_for(self, tenant, *, register=True):
        if register:
            self.org(tenant)
        rubric = self.rubric(tenant)
        session = self.session(tenant, self.family(tenant, rubric), rubric)
        self.ids.append(session)
        return session

    def call(
        self,
        tenant,
        session,
        *,
        turn=None,
        tool=None,
        purpose="candidate_workspace_assistant_turn",
        score_run=None,
        dimension=None,
        job=None,
        latency=100,
        tokens=20,
        body=None,
        params=None,
        finish="stop",
        age=0,
        step=None,
    ):
        call = self.identity()
        if turn is not None and step is None:
            step = self.steps.get((tenant, turn), 0)
            self.steps[tenant, turn] = step + 1
        self.conn.execute(
            text("""INSERT INTO llm_call_records (id, tenant_id, agent_type, provider,
            model_id_called, model_id_served, purpose, session_id, request_fingerprint, request_params,
            score_run_id, dimension, assistant_turn_id, tool_invocation_id, job_id, raw_response_body,
            finish_reason, latency_ms, prompt_tokens, completion_tokens, step_index, created_at)
            VALUES (:id, :tenant, 'assistant', 'litellm', :secret, :secret, :purpose, :session, :id,
            CAST(:params AS json), :score_run, :dimension, :turn, :tool, :job, :body, :finish, :latency,
            :tokens, :tokens, :step, :created)"""),
            dict(
                id=call,
                tenant=tenant,
                session=session,
                secret=SECRET,
                step=step,
                purpose=purpose,
                params=json.dumps(params if params is not None else {"text": SECRET}),
                score_run=score_run,
                dimension=dimension,
                turn=turn,
                tool=tool,
                job=job,
                body=body
                if body is not None
                else json.dumps(
                    {
                        "text": SECRET,
                        "usage": {
                            "completion_tokens_details": {"reasoning_tokens": 3},
                            "prompt_tokens_details": {"cached_tokens": 7},
                        },
                    }
                ),
                finish=finish,
                latency=latency,
                tokens=tokens,
                created=self.now - timedelta(days=age),
            ),
        )
        return call

    def tool(self, tenant, session, turn, step, name="write", status="completed", error=None, age=0, result=None):
        invocation = self.identity()
        self.conn.execute(
            text("""INSERT INTO candidate_workspace_tool_invocations (invocation_id, tenant_id,
            session_id, assistant_turn_id, request_message_id, step_index, provider_tool_call_id, tool_name,
            arguments, status, result, result_sha256, error_code, created_at, updated_at, completed_at)
            VALUES (:id, :tenant, :session, :turn, :id, :step, :secret, :name, CAST(:args AS json), :status,
            CAST(:result AS json), :sha, :error, :at, :at, :completed)"""),
            dict(
                id=invocation,
                tenant=tenant,
                session=session,
                turn=turn,
                step=step,
                secret=SECRET,
                name=name,
                args=json.dumps({"text": SECRET + "é"}, ensure_ascii=False),
                status=status,
                result=json.dumps(result if result is not None else {"text": SECRET})
                if status == "completed"
                else None,
                sha="a" * 64 if status == "completed" else None,
                error=error,
                at=self.now - timedelta(days=age),
                completed=None if status == "requested" else self.now,
            ),
        )
        return invocation

    def score_run(self, tenant, session):
        run = self.identity()
        self.conn.execute(
            text("""INSERT INTO score_runs (id, tenant_id, session_id, scorer_version,
            rubric_record_id, rubric_version, is_current, created_at)
            VALUES (:id, :tenant, :session, :secret, :id, '1.0', false, :now)"""),
            dict(id=run, tenant=tenant, session=session, secret=SECRET, now=self.now),
        )
        return run

    def job(self, tenant, status="completed", *, age=0, attempts=1, job_type="score"):
        job = self.identity()
        at = self.now - timedelta(days=age)
        self.conn.execute(
            text("""INSERT INTO job_runs (id, tenant_id, created_by, job_type, target_type,
            target_id, status, request_payload, result_payload, attempt_count, max_attempts, created_at,
            updated_at, next_attempt_at) VALUES (:id, :tenant, :secret, :type, 'session', :secret, :status,
            CAST(:payload AS json), CAST(:payload AS json), :attempts, 3, :at, :at, :ready)"""),
            dict(
                id=job,
                tenant=tenant,
                secret=SECRET,
                type=job_type,
                status=status,
                payload=json.dumps({"text": SECRET}),
                attempts=attempts,
                at=at,
                ready=at + timedelta(seconds=1) if status == "pending" else None,
            ),
        )
        for number in range(1, attempts + 1):
            started = at + timedelta(seconds=number * 2)
            self.attempt(tenant, job, number, started)
        return job

    def attempt(self, tenant, job, number, started):
        self.conn.execute(
            text("""INSERT INTO job_attempts (id, tenant_id, job_id, attempt_no, status,
            error_code, error_detail, started_at, completed_at) VALUES (:id, :tenant, :job, :number,
            'completed', NULL, :secret, :started, :ended)"""),
            dict(
                id=self.identity(),
                tenant=tenant,
                job=job,
                number=number,
                secret=SECRET,
                started=started,
                ended=started + timedelta(seconds=1),
            ),
        )

    def reply(self, tenant, session, payload, *, age=0, failed=False):
        position = self.conn.scalar(
            text(
                "SELECT coalesce(max(stream_position), 0) + 1 FROM event_logs "
                "WHERE tenant_id = :tenant AND session_id = :session"
            ),
            {"tenant": tenant, "session": session},
        )
        self.conn.execute(
            text("""INSERT INTO event_logs (id, tenant_id, session_id, event_type, payload,
            created_at, stream_position, occurred_at, schema_version, actor, producer_event_id)
            VALUES (:id, :tenant, :session, :type, CAST(:payload AS json), :at, :position, :at, '1',
            'system', :id)"""),
            dict(
                id=self.identity(),
                tenant=tenant,
                session=session,
                type="feedback_chat_reply_failed" if failed else "feedback_chat_reply_delivered",
                payload=payload if isinstance(payload, str) else json.dumps(payload),
                at=self.now - timedelta(days=age),
                position=position,
            ),
        )


def seed_metrics(conn):
    seed = LatencySeed(conn)
    sessions = {tenant: seed.session_for(tenant) for tenant in ("tenant_a", "tenant_b")}
    for tenant, number in (("tenant_a", 5), ("tenant_b", 4)):
        session = sessions[tenant]
        for _ in range(number):
            turn = seed.identity()
            # Compile errors complete the receipt and let the turn try another mutation.
            failed = seed.tool(
                tenant,
                session,
                turn,
                0,
                result=changeset_compile_error_result(
                    tool_name="write", error_code="write_file_invalid", error_detail=SECRET
                ),
            )
            last = seed.tool(tenant, session, turn, 1)
            seed.call(tenant, session, turn=turn, tool=failed)
            seed.call(tenant, session, turn=turn, tool=last)
            seed.call(tenant, session, turn=turn, latency=200, tokens=40)
            run = seed.score_run(tenant, session)
            for purpose, count in (("steps_judge", 5), ("steps_cards", 4)):
                for _ in range(count):
                    seed.call(
                        tenant,
                        session,
                        purpose=purpose,
                        score_run=run,
                        dimension="diligence",
                        params={"reasoning_tokens": 9, "http_status": 200, "text": SECRET},
                        body="",
                    )
            seed.job(tenant, attempts=2)
            reply = seed.identity()
            for _ in range(2):
                seed.call(tenant, session, purpose="feedback_assistant_chat", job=reply)
            # A helper call shares the reply id but has its own purpose.
            seed.call(tenant, session, purpose="feedback_tip_repair", job=reply)
            seed.reply(tenant, session, {"message_id": reply, "queue_wait_ms": 300, "model_ms": 400, "text": SECRET})
        seed.job(tenant, status="pending", attempts=0)
        # Exclude old and future rows in each source, including attempts on old jobs.
        for age in (31, -1):
            turn = seed.identity()
            tool = seed.tool(tenant, session, turn, 0, age=age)
            seed.call(tenant, session, turn=turn, tool=tool, age=age)
            seed.call(tenant, session, purpose="steps_judge", age=age)
            seed.job(tenant, age=age)
            seed.reply(tenant, session, {"queue_wait_ms": 9999, "model_ms": 9999}, age=age)
    return seed


def line(tenant, section, group, metric, n, values=None, *, prefix=PREFIX):
    result = prefix + f"tenant={tenant} section={section} group={group} metric={metric} n={n}"
    if values is not None:
        result += " " + " ".join(f"{key}={value:.3f}" for key, value in zip(("p50", "p90", "p95", "max"), values))
    return result


def assert_safe_output(lines, prefix, seed):
    """Every complete NOTICE follows one grammar, including the window and registry total."""
    timestamp = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d{1,6})?\+00"
    number = r"-?\d+\.\d{3}"
    grammar = re.compile(
        re.escape(prefix)
        + rf"(?:window_start={timestamp} window_end={timestamp}"
        + r"|tenant=[A-Za-z0-9][A-Za-z0-9_-]{0,99} section=[a-z_]+ group=[a-z0-9_]+"
        + rf" metric=[a-z_]+ n=(?P<n>\d+)(?P<percentiles> p50={number} p90={number}"
        + rf" p95={number} max={number})?"
        + r"|registered_tenants=\d+)"
    )
    assert lines
    for value in lines:
        match = grammar.fullmatch(value)
        assert match is not None, value
        if match.group("percentiles") is not None:
            assert int(match.group("n")) >= 5
        assert SECRET not in value
        assert not any(identifier in value for identifier in seed.ids)
    window = [value for value in lines if value.startswith(prefix + "window_start=")]
    assert len(window) == 1
    start, end = window[0].removeprefix(prefix + "window_start=").split(" window_end=")
    assert datetime.fromisoformat(end) - datetime.fromisoformat(start) == timedelta(days=30)
    assert lines[-1].startswith(prefix + "registered_tenants=")


def compare_rls_roles(plane, filename, protected_tables):
    """Run the same census as a superuser and as a role bound by forced RLS."""
    body = (ONE_SHOTS_DIR / filename).read_text().split("BEGIN;\n", 1)[1].rsplit("ROLLBACK;", 1)[0]
    # exec_driver_sql sends the text through psycopg's placeholder parser.
    body = body.replace("%", "%%")
    role = "latency_" + uuid4().hex[:12]
    received = []
    with plane.engine.connect() as conn, conn.begin() as transaction:
        seed = seed_metrics(conn)
        protected = conn.scalars(
            text("SELECT relforcerowsecurity FROM pg_class WHERE relname = ANY(:tables)"),
            {"tables": list(protected_tables)},
        ).all()
        assert len(protected) == len(protected_tables) and all(protected)
        conn.exec_driver_sql(f'CREATE ROLE "{role}" NOLOGIN NOSUPERUSER NOBYPASSRLS')
        conn.exec_driver_sql(f'GRANT SELECT ON ALL TABLES IN SCHEMA public TO "{role}"')
        conn.connection.driver_connection.add_notice_handler(
            lambda diagnostic: received.append(diagnostic.message_primary)
        )
        conn.exec_driver_sql(body)
        expected = received[:]
        received.clear()
        conn.exec_driver_sql(f'SET LOCAL ROLE "{role}"')
        conn.exec_driver_sql(body)
        assert received == expected
        transaction.rollback()
    return received, seed


def bind_tool_writer(monkeypatch, conn):
    """Use the real receipt writer in this seed transaction, including its emitted events."""
    from sqlalchemy.orm import sessionmaker

    from app.repositories.sql_store import SQLStore
    from app.services import candidate_workspace_tool_invocations

    factory = sessionmaker(bind=conn, join_transaction_mode="create_savepoint")
    monkeypatch.setattr(candidate_workspace_tool_invocations, "store", SQLStore(session_factory=factory))


def assert_read_only(filename):
    path = ONE_SHOTS_DIR / filename
    code = "\n".join(value.split("--", 1)[0] for value in path.read_text().splitlines())
    assert code.count("BEGIN;") == 1 and "SET TRANSACTION READ ONLY;" in code
    assert code.rstrip().endswith("ROLLBACK;")
    assert "statement_timeout = '300s'" in code and "lock_timeout = '5s'" in code
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|MERGE|CREATE|ALTER|DROP|TRUNCATE|COMMIT|COPY|GRANT|REVOKE)\b", code)
