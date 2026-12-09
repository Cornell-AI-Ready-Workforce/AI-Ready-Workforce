"""lifecycle-census-read.sql counts lifecycle rows per registered tenant, prints no row content and changes nothing."""
from datetime import timedelta
import json
import re
from uuid import uuid4

from alembic import command
import psycopg
import pytest
from tests.job_rollout_fixtures import revision_refusal
from sqlalchemy import text

from rubric_backfill_fixtures import Seed, digests, notices, plane
from scripts.apply_schema_one_shot import ONE_SHOTS_DIR

__all__ = ["plane"]
FILE = "lifecycle-census-read.sql"
SECRET = "census-secret"
P = "lifecycle-census-read: "
# A stored \u0000 escape makes PostgreSQL JSON functions fail and quote the value in the error context.
NUL = SECRET + "@example.com\u0000"
SESSIONS = "active, scored, submitted, void"
JOBS = "completed, failed_permanent, pending, retrying, running"
ATTEMPTS = "completed, failed, interrupted, running"
# Later additive migrations preserve the census tables and read policies.
ACCEPTED = ("20261110_0002_job_idempotency", "20261110_0003_assignment_modes",
            "20261111_0001_judge_checkpoints", "20261115_0001_score_promotions", "20261113_0001_call_metrics",
            "20261202_0001_query_indexes")
EXPECTED = [
    # _seed analyzes sessions only; the other tables have no planner estimate.
    P + "sessions 14 (planner estimate 14); status active 1, ready 1, scored 1, submitted 9, unprintable 1, void 1",
    P + f"  sessions status ready outside {SESSIONS}: tenant tenant_b 1",
    P + f"  sessions status unprintable outside {SESSIONS}: tenant tenant_b 1",
    P + "job_runs 8 (planner estimate unknown); status cancelled 1, completed 4, pending 1, retrying 1, running 1",
    P + f"  job_runs status cancelled outside {JOBS}: tenant tenant_b 1",
    P + "job_attempts 6 (planner estimate unknown); status failed 1, interrupted 1, running 2, stale 1, unprintable 1",
    P + f"  job_attempts status stale outside {ATTEMPTS}: tenant tenant_b 1",
    P + f"  job_attempts status unprintable outside {ATTEMPTS}: tenant tenant_b 1",
    P + "job_runs with more than one running attempt 1",
    P + "interrupted submissions quiet 60 s or more (upper bound, deadline not evaluated; unparsable policy "
        "excluded): no session_submitted event 2; assessment with the event and no score job 3",
    P + "unparsable json: sessions.policy of quiet submitted 1; ai_policy 1; sso_config 1",
    # {"model": .., "provider": ..} and {"model,provider": ..} print as two lines.
    P + "ai_policy keys {model,provider} other 0: tenants 2",
    P + "ai_policy keys {model} other 3: tenants 1",
    P + "ai_policy keys {} other 1: tenants 2",
    P + "sso auto_provision on 3; off 1; no sso_config 1; no tenant_configs row 1",
    P + "memberships role admin 3; active 2",
    P + "7 registered tenants; registered tenants only; memberships count every tenant",
]


class CensusSeed(Seed):
    def session(self, tenant, status, *, age=120, assessment=True, event=False, score_job=False, score_key=None,
                score_scope=None, note=SECRET):
        session_id, family_id = self._id(), self.family(tenant, self.rubric())
        policy = {"assessment_mode": "assessment" if assessment else "practice", "note": note}
        self.conn.execute(text("""INSERT INTO sessions (id, tenant_id, task_family_id, candidate_id, status,
            instrument_snapshot, instrument_case_id, instrument_case_title, instrument_assessment_format, policy,
            config_snapshot, final_response, created_at, updated_at) VALUES (:id, :tenant, :family, :candidate,
            :status, '{}'::json, :case_id, 'Seed', 'analysis_simulation', CAST(:policy AS json), '{}'::json, :secret,
            :at, :at)"""), {"id": session_id, "tenant": tenant, "family": family_id, "candidate": SECRET + "-candidate",
            "status": status, "case_id": self._id(), "policy": json.dumps(policy), "secret": SECRET,
            "at": self.now - timedelta(seconds=age)})
        if event:
            self.conn.execute(text("""INSERT INTO event_logs (id, tenant_id, session_id, event_type, payload, created_at,
                stream_position, occurred_at, schema_version, actor, producer_event_id) VALUES (:id, :tenant, :session,
                'session_submitted', CAST(:payload AS json), :now, 1, :now, '1', 'system', :id)"""),
                {"id": self._id(), "tenant": tenant, "session": session_id, "now": self.now,
                 "payload": json.dumps({"text": SECRET})})
        if score_job:
            self.run(tenant, "completed", job_type="score", target=session_id, scope=score_scope or f"{tenant}:score",
                     key=score_key or f"score-session-{session_id}")
        return session_id

    def run(self, tenant, status, attempts=(), *, job_type="generate", target="c", scope=None, key=None):
        job_id = self._id()
        self.conn.execute(text("""INSERT INTO job_runs (id, tenant_id, created_by, job_type, target_type, target_id,
            status, request_payload, result_payload, idempotency_scope, idempotency_key, created_at, updated_at)
            VALUES (:id, :tenant, 'staff', :job_type, 'session', :target, :status, CAST(:payload AS json),
            CAST(:payload AS json), :scope, :key, :now, :now)"""),
            {"id": job_id, "tenant": tenant, "job_type": job_type, "target": target, "status": status,
             "payload": json.dumps({"text": SECRET}), "scope": scope, "key": key, "now": self.now})
        for number, attempt in enumerate(attempts, 1):
            self.conn.execute(text("""INSERT INTO job_attempts (id, tenant_id, job_id, attempt_no, status, error_detail,
                started_at) VALUES (:id, :tenant, :job, :number, :status, :secret, :now)"""),
                {"id": self._id(), "tenant": tenant, "job": job_id, "number": number, "status": attempt,
                 "secret": SECRET, "now": self.now})

    def config(self, tenant, ai_policy, sso_config):
        self.conn.execute(text("""INSERT INTO tenant_configs (tenant_id, branding, ai_policy, review_policy, sso_config,
            integration_config, created_at, updated_at) VALUES (:tenant, '{}'::json, CAST(:ai AS json), '{}'::json,
            CAST(:sso AS json), '{}'::json, :now, :now)"""),
            {"tenant": tenant, "ai": json.dumps(ai_policy), "now": self.now,
             "sso": sso_config if isinstance(sso_config, str) else json.dumps(sso_config)})

    def membership(self, tenant, role, active=True):
        self.conn.execute(text("""INSERT INTO memberships (id, user_id, tenant_id, role, is_active, created_at,
            updated_at) VALUES (:id, :user, :tenant, :role, :active, :now, :now)"""),
            {"id": self._id(), "user": SECRET + "@example.com", "tenant": tenant, "role": role, "active": active,
             "now": self.now})


def _seed(conn) -> list[str]:
    seed = CensusSeed(conn)
    seed.org("tenant_a"), seed.org("tenant_b")
    seed.public_profile("tenant_c"), seed.public_profile("tenant_e")
    ids = [
        seed.session("tenant_a", "active"),
        seed.session("tenant_a", "scored", event=True, score_job=True),
        # Complete: event and score job. Interrupted: no event; event and no score job.
        seed.session("tenant_a", "submitted", event=True, score_job=True),
        seed.session("tenant_a", "submitted"),
        seed.session("tenant_a", "submitted", event=True),
        # Not counted: inside the 60 s quiet period; not an assessment session.
        seed.session("tenant_a", "submitted", age=10),
        seed.session("tenant_a", "submitted", event=True, assessment=False),
        # Counted as no score job: the score job has the right type and target but another key.
        seed.session("tenant_a", "submitted", event=True, score_job=True, score_key="score-session-other"),
        # Counted as no score job: the right key under another tenant's scope.
        seed.session("tenant_a", "submitted", event=True, score_job=True, score_scope="tenant_b:score"),
        # Not parsed and not counted as interrupted: its policy holds a \u0000 escape.
        seed.session("tenant_a", "submitted", note=NUL),
        seed.session("tenant_b", "submitted"),
        seed.session("tenant_b", "ready"),
        seed.session("tenant_b", "void"),
        seed.session("tenant_b", SECRET + "\nx"),
    ]
    seed.run("tenant_a", "running", ["interrupted", "running", "running"])
    seed.run("tenant_b", "cancelled", ["stale", SECRET + "@x"])
    seed.run("tenant_b", "retrying", ["failed"])
    # tenant_d has only a job, so only job_dispatch_summary names it. tenant_e has no tenant_configs row.
    seed.run("tenant_d", "pending")
    seed.config("tenant_a", {"provider": SECRET, "model": SECRET}, {"auto_provision": True, "issuer": SECRET})
    # Keys that are not identifier-shaped are counted, not printed: an address, a separator, a newline.
    seed.config("tenant_b", {"model": SECRET, SECRET + "@example.com": 1, SECRET + ",}": 1, SECRET + "\nx": 1}, {})
    # oidc.py reads auto_provision with bool(): the string "false" is on and 0 is off.
    seed.config("tenant_c", {"model": "m", "provider": "p"}, {"auto_provision": "false"})
    seed.config("tenant_d", {"model,provider": 1}, {"auto_provision": 0, "issuer": SECRET})
    # A \u0000 escape: tenant_f's ai_policy and tenant_g's sso_config are counted as unparsable and not read.
    seed.org("tenant_f"), seed.org("tenant_g")
    seed.config("tenant_f", {"note": NUL}, {"auto_provision": True})
    seed.config("tenant_g", {"model,provider": 2}, {"issuer": NUL})
    seed.membership("tenant_a", "admin"), seed.membership("tenant_a", "admin", active=False)
    seed.membership("tenant_b", "admin"), seed.membership("tenant_b", "org_admin")
    conn.execute(text("ANALYZE sessions"))
    return ids


def _force_rls(plane) -> dict[str, bool]:
    with plane.engine.connect() as conn:
        return dict(conn.execute(text("SELECT relname, relforcerowsecurity FROM pg_class "
                                      "WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'")).all())


@pytest.mark.parametrize("revision", ACCEPTED)
def test_census_counts_each_registered_tenant_prints_no_content_and_changes_nothing(capsys, plane, revision):
    command.upgrade(plane.cfg, revision)
    with plane.engine.begin() as conn:
        ids = _seed(conn)
    before, force = digests(plane), _force_rls(plane)
    assert all(force[table] for table in ("sessions", "event_logs", "job_runs", "job_attempts", "tenant_configs"))

    lines = notices(capsys, plane, FILE)

    assert lines == EXPECTED
    assert not [line for line in lines if SECRET in line or any(session_id in line for session_id in ids)]
    assert digests(plane) == before and _force_rls(plane) == force


def test_census_matches_between_a_role_under_forced_rls_and_a_superuser(plane):
    command.upgrade(plane.cfg, ACCEPTED[-1])
    body = (ONE_SHOTS_DIR / FILE).read_text().split("BEGIN;\n", 1)[1].rsplit("ROLLBACK;", 1)[0]
    role = "census_" + uuid4().hex[:12]
    received: list[str] = []
    with plane.engine.connect() as conn, conn.begin() as transaction:
        _seed(conn)
        # Transactional: the rollback below drops the role with the seed rows.
        conn.exec_driver_sql(f'CREATE ROLE "{role}" NOLOGIN NOSUPERUSER NOBYPASSRLS')
        conn.exec_driver_sql(f'GRANT SELECT ON ALL TABLES IN SCHEMA public TO "{role}"')
        driver = conn.connection.driver_connection
        driver.add_notice_handler(lambda diagnostic: received.append(diagnostic.message_primary))
        conn.exec_driver_sql(body)
        as_superuser = received[:]
        received.clear()
        conn.exec_driver_sql(f'SET LOCAL ROLE "{role}"')
        assert conn.scalar(text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")) is False
        conn.exec_driver_sql(body)
        transaction.rollback()
    assert as_superuser == EXPECTED and received == EXPECTED
    assert not [line for line in received if SECRET in line or "\n" in line]


def test_census_withholds_row_text_when_a_json_read_fails(capsys, plane):
    command.upgrade(plane.cfg, "head")
    with plane.engine.begin() as conn:
        seed = CensusSeed(conn)
        seed.org("tenant_a")
        # A valid json number that overflows numeric: a JSON data error other than \u0000.
        seed.config("tenant_a", {}, '{"auto_provision": 1e1000000, "issuer": "' + SECRET + '@example.com"}')
    capsys.readouterr()
    with pytest.raises(psycopg.Error) as raised:
        notices(capsys, plane, FILE)
    error = raised.value
    assert error.diag.message_primary == "lifecycle-census-read: a JSON read failed; the row text is withheld"
    shown = " ".join(str(part) for part in (error, error.diag.message_detail, error.diag.context,
                                             error.diag.message_hint, capsys.readouterr().out))
    assert SECRET not in shown


def test_census_sql_has_no_write_and_ends_in_rollback():
    code = "\n".join(line.split("--", 1)[0] for line in (ONE_SHOTS_DIR / FILE).read_text().splitlines())
    assert code.count("BEGIN;") == 1 and "SET TRANSACTION READ ONLY;" in code and code.rstrip().endswith("ROLLBACK;")
    assert not re.findall(r"\b(INSERT|UPDATE|DELETE|MERGE|TRUNCATE|CREATE|ALTER|DROP|GRANT|REVOKE|LOCK|COPY|COMMIT|"
                          r"VACUUM|ANALYZE|REINDEX|CLUSTER|REFRESH|NOTIFY|SECURITY|nextval|setval)\b", code)


def test_census_refuses_another_version_before_any_read(capsys, plane):
    capsys.readouterr()
    with pytest.raises(psycopg.Error, match=revision_refusal(ACCEPTED)):
        notices(capsys, plane, FILE)
    assert "NOTICE" not in capsys.readouterr().out
