"""score-publication-read.sql counts unserved score reports per registered tenant, prints counts only, changes nothing."""
from datetime import timedelta
import json
import re

from alembic import command
import psycopg
import pytest
from tests.job_rollout_fixtures import revision_refusal
from sqlalchemy import text

from rubric_backfill_fixtures import Seed, digests, notices, plane
from scripts.apply_schema_one_shot import ONE_SHOTS_DIR, apply_schema_one_shot

__all__ = ["plane"]
FILE = "score-publication-read.sql"
SECRET = "publication-secret"
P = "score-publication-read: "
ACCEPTED = ("20261111_0001_judge_checkpoints", "20261115_0001_score_promotions", "20261113_0001_call_metrics",
            "20261202_0001_query_indexes")
# A stored \u0000 escape makes PostgreSQL JSON functions fail and quote the value in the error context.
NUL = SECRET + "\u0000"
# Stored statuses outside the declared sets: each must print as other, its text absent.
STRANGE = ("alice_smith", "carol_jones")
EXPECTED = [
    P + "report on a completed current run, no served feedback 16; required 8, not_required 3, preview 2, unread 1, "
        "other_protocol 2",
    P + "  not_required, session scored, current run score job completed: 3; judge checkpoints held 0",
    P + "  other_protocol, session scored, current run score job completed: 2; judge checkpoints held 0",
    P + "  preview, session scored, current run score job completed: 2; judge checkpoints held 0",
    P + "  required, session other, current run score job completed: 1; judge checkpoints held 0",
    P + "  required, session scored, current run score job completed: 2; judge checkpoints held 0",
    P + "  required, session scored, current run score job other: 1; judge checkpoints held 0",
    P + "  required, session submitted, current run score job failed_permanent: 2; judge checkpoints held 2",
    P + "  required, session submitted, current run score job none: 1; judge checkpoints held 0",
    P + "  required, session submitted, current run score job running: 1; judge checkpoints held 0",
    P + "  unread, session scored, current run score job completed: 1; judge checkpoints held 0",
    P + "required with judge checkpoints held by the current run score job 2; under any score job 3",
    P + "score jobs failed_permanent 4",
    P + "3 registered tenants; registered tenants only",
]


class PublicationSeed(Seed):
    def scored(self, tenant, status="scored", *, policy=None, run_status="completed", current=True, served=False,
               jobs=(), run_job=-1, protocol="steps_v1", task=None, preview=False, session_preview=False):
        """A session with a report on one score run; ``jobs`` are its score job statuses, oldest first, and
        ``jobs[run_job]`` ran the score run. ``protocol=None`` keeps the column default."""
        session_id, family_id = self._id(), self.family(tenant, self.rubric())
        self.conn.execute(text("""INSERT INTO sessions (id, tenant_id, task_family_id, candidate_id, status,
            instrument_snapshot, instrument_case_id, instrument_case_title, instrument_assessment_format, policy,
            config_snapshot, final_response, created_at, updated_at, is_preview) VALUES (:id, :tenant, :family, :secret,
            :status, '{}'::json, :case_id, 'Seed', 'analysis_simulation', CAST(:policy AS json), '{}'::json, :response,
            :now, :now, :session_preview)"""), {"id": session_id, "tenant": tenant, "family": family_id,
            "status": status, "secret": SECRET, "response": SECRET, "session_preview": session_preview,
            "case_id": self._id(), "policy": json.dumps({"note": SECRET, **(policy or {})}), "now": self.now})
        job_ids = [self.score_job(tenant, job_status, session_id, minutes) for minutes, job_status in
                   enumerate(jobs)]
        run_id, result_id = self._id(), self._id()
        self.conn.execute(text("""INSERT INTO score_runs (id, tenant_id, session_id, scorer_version, rubric_record_id,
            rubric_version, status, is_current, created_at, job_id) VALUES (:id, :tenant, :session, 's1', :secret,
            '1.0', :status, :current, :now, :job)"""), {"id": run_id, "tenant": tenant, "session": session_id,
            "secret": SECRET, "status": run_status, "current": current, "now": self.now,
            "job": job_ids[run_job] if job_ids else None})
        protocol_column, protocol_value = (", scoring_protocol", ", :protocol") if protocol else ("", "")
        self.conn.execute(text(f"""INSERT INTO score_results (id, tenant_id, session_id, score_run_id,
            objective_metrics, dimension_scores, confidence, needs_human_review, scorer_version, rubric_version,
            task_family_version, model_id, trigger_codes, trigger_impacts, scored_at, llm_traces,
            dimension_evidence{protocol_column}) VALUES (:id, :tenant, :session, :run, CAST(:secret_json AS json),
            CAST(:secret_json AS json), 1, false, 's1', '1.0', '1', 'm', '[]'::json, '[]'::json, :now, '[]'::json,
            CAST(:secret_json AS json){protocol_value})"""),
            {"id": result_id, "tenant": tenant, "session": session_id, "run": run_id, "now": self.now,
             "secret_json": json.dumps({"text": SECRET}), "protocol": protocol})
        self.conn.execute(text("""INSERT INTO reports (session_id, tenant_id, score_result_id, payload, created_at,
            updated_at) VALUES (:session, :tenant, :result, CAST(:payload AS json), :now, :now)"""),
            {"session": session_id, "tenant": tenant, "result": result_id, "now": self.now,
             "payload": json.dumps({"score_result": {"id": result_id}, "text": SECRET})})
        if served:
            self.conn.execute(text("""INSERT INTO event_logs (id, tenant_id, session_id, event_type, payload,
                created_at, stream_position, occurred_at, schema_version, actor, producer_event_id) VALUES (:id,
                :tenant, :session, 'feedback_instance_served', CAST(:payload AS json), :now, 1, :now, '1', 'system',
                :id)"""), {"id": self._id(), "tenant": tenant, "session": session_id, "now": self.now,
                "payload": json.dumps({"text": SECRET})})
        if task is not None:
            self.conn.execute(text("""INSERT INTO assessment_participants (id, tenant_id, task_family_id, is_preview,
                session_id, participant_label, participant_email, launch_token_hash, launch_metadata, attempt_index,
                attempt_role, created_at, updated_at) VALUES (:id, :tenant, :family, :preview, :session, :secret,
                :secret, :hash, '{}'::json, :task, 'assessment', :now, :now)"""),
                {"id": self._id(), "tenant": tenant, "family": family_id, "preview": preview, "session": session_id,
                 "secret": SECRET, "hash": self._id(), "task": task, "now": self.now})
        return session_id, run_id, job_ids

    def score_job(self, tenant, status, target, minutes=0, job_type="score"):
        job_id = self._id()
        self.conn.execute(text("""INSERT INTO job_runs (id, tenant_id, created_by, job_type, target_type, target_id,
            status, request_payload, created_at, updated_at) VALUES (:id, :tenant, 'staff', :job_type, 'session',
            :target, :status, CAST(:payload AS json), :at, :at)"""),
            {"id": job_id, "tenant": tenant, "job_type": job_type, "target": target, "status": status,
             "payload": json.dumps({"text": SECRET}), "at": self.now + timedelta(minutes=minutes)})
        return job_id

    def checkpoint(self, tenant, job_id, session_id, run_id):
        self.conn.execute(text("""INSERT INTO steps_judge_checkpoints (tenant_id, job_id, dimension, session_id,
            source_score_run_id, source_job_attempt, payload_version, binding_sha256, binding_manifest, payload_sha256,
            payload, created_at) VALUES (:tenant, :job, 'description', :session, :run, 1, 1, 'b', '{}'::json, 'p',
            CAST(:payload AS json), :now)"""), {"tenant": tenant, "job": job_id, "session": session_id, "run": run_id,
            "payload": json.dumps({"text": SECRET}), "now": self.now})


def _seed(conn) -> list[str]:
    seed = PublicationSeed(conn)
    seed.org("tenant_a"), seed.public_profile("tenant_c")
    reflection = {"feedback_condition": "self_reflection"}
    sessions = [
        # Not counted: served; a report on a non-current run; a report on a running run.
        seed.scored("tenant_a", served=True, jobs=["completed"]),
        seed.scored("tenant_a", current=False, jobs=["completed"]),
        seed.scored("tenant_a", run_status="running", jobs=["running"]),
        # required: no feedback_condition key (ai_feedback); the run's job holds checkpoints.
        seed.scored("tenant_a", "submitted", jobs=["failed_permanent"]),
        seed.scored("tenant_a", "submitted", policy={"feedback_condition": "ai_feedback"}, jobs=["running"]),
        # required: self_reflection Task 2.
        seed.scored("tenant_a", policy=reflection, jobs=["completed"], task=2),
        # The run's job is completed; an older failed_permanent job holds checkpoints (under any score job only).
        seed.scored("tenant_a", jobs=["failed_permanent", "completed"]),
        seed.scored("tenant_a", STRANGE[0], jobs=["completed"]),
        # The run's job is the older failed_permanent one, which holds checkpoints; a newer job is pending.
        seed.scored("tenant_a", "submitted", jobs=["failed_permanent", "pending"], run_job=0),
        seed.scored("tenant_a", jobs=[STRANGE[1]]),
        # not_required: self_reflection Task 1, and a self_reflection preview, which steps_records reads as Task 1.
        seed.scored("tenant_a", policy=reflection, jobs=["completed"], task=1),
        seed.scored("tenant_a", policy=reflection, jobs=["completed"], task=2, preview=True),
        seed.scored("tenant_a", policy={"study_exit": True}, jobs=["completed"], task=2),
        # preview: an ai_feedback staff family preview, marked on the participant row or on the session row only.
        seed.scored("tenant_a", jobs=["completed"], task=1, preview=True),
        seed.scored("tenant_a", jobs=["completed"], session_preview=True),
        # unread: the stored policy holds a \u0000 escape.
        seed.scored("tenant_a", policy={"feedback_condition": NUL}, jobs=["completed"]),
        # other_protocol: the column default and a retired protocol; the serve refuses both.
        seed.scored("tenant_a", jobs=["completed"], protocol=None),
        seed.scored("tenant_a", jobs=["completed"], protocol="moves_v1"),
        # tenant_c is registered by its public profile; this session has no score job.
        seed.scored("tenant_c", "submitted"),
    ]
    for session_id, run_id, jobs in (sessions[3], sessions[6], sessions[8]):
        seed.checkpoint("tenant_a", jobs[0], session_id, run_id)
    # tenant_d has jobs only: job_dispatch_summary names it. A generate job does not count.
    seed.score_job("tenant_d", "failed_permanent", "x")
    seed.score_job("tenant_d", "failed_permanent", "x", job_type="generate")
    return [value for session_id, run_id, jobs in sessions for value in (session_id, run_id, *jobs)]


@pytest.mark.parametrize("revision", ACCEPTED)
def test_counts_each_registered_tenant_print_no_content_and_change_nothing(capsys, plane, revision):
    command.upgrade(plane.cfg, revision)
    with plane.engine.begin() as conn:
        ids = _seed(conn)
    before = digests(plane)

    lines = notices(capsys, plane, FILE)

    assert lines == EXPECTED
    assert not [line for line in lines if any(value in line for value in (SECRET, *STRANGE, *ids))]
    assert digests(plane) == before


def test_the_sql_has_no_write_and_ends_in_rollback():
    code = "\n".join(line.split("--", 1)[0] for line in (ONE_SHOTS_DIR / FILE).read_text().splitlines())
    assert code.count("BEGIN;") == 1 and "SET TRANSACTION READ ONLY;" in code and code.rstrip().endswith("ROLLBACK;")
    assert not re.findall(r"\b(INSERT|UPDATE|DELETE|MERGE|TRUNCATE|CREATE|ALTER|DROP|GRANT|REVOKE|LOCK|COPY|COMMIT|"
                          r"VACUUM|ANALYZE|REINDEX|CLUSTER|REFRESH|NOTIFY|SECURITY|nextval|setval)\b", code)
    head = (ONE_SHOTS_DIR / FILE).read_text().split("DO $$", 1)[0]
    assert "SET LOCAL statement_timeout = '300s';\nSET LOCAL lock_timeout = '5s';\n" in head


def test_refuses_another_version_before_any_read(capsys, plane):
    capsys.readouterr()
    with pytest.raises(psycopg.Error, match=revision_refusal(ACCEPTED)):
        notices(capsys, plane, FILE)
    assert "NOTICE" not in capsys.readouterr().out


def test_every_handler_branch_but_the_refusal_raises_the_fixed_line():
    sql = (ONE_SHOTS_DIR / FILE).read_text()
    assert not [word for word in ("SQLERRM", "PG_EXCEPTION_DETAIL", "PG_EXCEPTION_CONTEXT", "GET STACKED DIAGNOSTICS")
                if word in sql]
    handlers = re.findall(r"\nEXCEPTION\n(.*?)\nEND \$\$;", sql, re.S)
    assert len(handlers) == sql.count("DO $$") == 2
    fixed = re.compile(r"RAISE EXCEPTION USING ERRCODE = (?:'(\w{5})'|SQLSTATE), MESSAGE = 'score-publication-read: "
                       r"failed: SQLSTATE (?:\1 \w+|' \|\| SQLSTATE\s+\|\| ' other); nothing read';")
    named = ["lock_not_available", "query_canceled", "deadlock_detected", "OTHERS"]
    for handler, own in zip(handlers, (["SQLSTATE 'SPR01'"], [])):
        branches = re.split(r"\n {4}WHEN ", handler)[1:]
        assert [branch.split(" THEN", 1)[0] for branch in branches] == [*own, *named]
        if own:
            assert branches[0].split(" THEN", 1)[1].strip() == "RAISE;"
        for branch in branches[len(own):]:
            assert fixed.fullmatch(branch.split(" THEN", 1)[1].strip()), branch


@pytest.mark.parametrize("timeouts,hold,line", [
    (("1s", "300s"), "reports", "SQLSTATE 55P03 lock_not_available"),
    (("30s", "1s"), "reports", "SQLSTATE 57014 query_canceled"),
    (("1s", "300s"), "alembic_version", "SQLSTATE 55P03 lock_not_available"),
])
def test_a_timeout_prints_one_fixed_line_with_no_row_location_statement_or_value(
        capsys, plane, tmp_path, timeouts, hold, line):
    # A copy with shorter timeouts; the reviewed file keeps 5 s and 300 s.
    sql = (ONE_SHOTS_DIR / FILE).read_text()
    sql = sql.replace("lock_timeout = '5s'", f"lock_timeout = '{timeouts[0]}'", 1)
    (tmp_path / FILE).write_text(sql.replace("statement_timeout = '300s'", f"statement_timeout = '{timeouts[1]}'", 1))
    command.upgrade(plane.cfg, ACCEPTED[-1])
    with plane.engine.begin() as conn:
        ids = _seed(conn)
    capsys.readouterr()
    with plane.engine.connect() as holder:
        holder.begin()
        holder.execute(text(f"LOCK TABLE {hold} IN ACCESS EXCLUSIVE MODE"))
        with pytest.raises(psycopg.Error) as raised:
            apply_schema_one_shot(database_url=plane.url, filename=FILE, one_shots_dir=tmp_path)
        holder.rollback()

    error = raised.value
    assert error.diag.message_primary == P + f"failed: {line}; nothing read"
    assert re.fullmatch(r"PL/pgSQL function inline_code_block line \d+ at RAISE", error.diag.context)
    assert error.diag.message_detail is None and error.diag.message_hint is None
    output = capsys.readouterr()
    assert output.out == output.err == ""
    shown = " ".join(str(part) for part in (error, error.diag.context, output.out, output.err))
    assert not [word for word in ("reports", "event_logs", "SELECT", SECRET, *ids) if word in shown]


def test_the_run_note_shows_the_seeded_output():
    note = (ONE_SHOTS_DIR / "score-publication-read.md").read_text()
    assert [line for line in EXPECTED if line not in note] == []
