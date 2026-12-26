"""Run the read-only census over isolated, synthetic tenants under forced RLS."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import re
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from aiw_scoring.engine_api import unit_sha256
from scripts.apply_schema_one_shot import ONE_SHOTS_DIR
from tests.library_org_read_fixtures import LibrarySeed
from tests.rubric_backfill_fixtures import Seed

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]
FILE = "unit-pin-census-read.sql"
PREFIX = "unit-pin-census: "
EMAIL = "snapshot-person@example.invalid"
PRIVATE_LABEL = "Unsafe\nLabel"
OLD_SHA = "a" * 64
NEW_SHA = "b" * 64
BASE_SHA = "c" * 64
DERIVE_SHA = "d" * 64
BINDING_SHA = "e" * 64
FACTS_SHA = "f" * 64
RUBRIC_SHA = "1" * 64
LAUNCH = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
LAUNCH_TEXT = "2026-01-02 03:04:05+00"
LATER_TEXT = "2026-01-02 03:04:06+00"

RUBRIC_PATH = "unit/derivation.json"
PACKAGE = "src/aiw_research/schemas/"
BINDING = {"scoring_binding": {"binding_sha256": BINDING_SHA, "facts_sha256": FACTS_SHA}}
CURRENT = {
    "files": {
        "scenario/é.txt": 'Quotes " and backslash \\ and tab \t',
        RUBRIC_PATH: json.dumps({
            "base": {"file": PACKAGE + "rubrics/study1-draft11.json", "sha256": BASE_SHA},
            "description_contract": {
                "derive": {"file": PACKAGE + "steps_v6/description-d13.derive.txt", "sha256": DERIVE_SHA},
                "wire": {"file": PACKAGE + EMAIL + ".json", "sha256": "bad-hash"},
            },
            "tiers": {"file": "unit/tiers.json", "sha256": "9" * 64},
        }),
    },
    "version_label": "sample_v2",
    "rubric": RUBRIC_PATH,
    "binding": "binding.json",
    "wording": None,
}
OLD = {
    "version_label": "sample_v1",
    "rubric": PACKAGE + "rubrics/study1-draft13.json",
    "binding": "binding.json",
    "files": {},
}
TABLES = ("assessment_participants", "scenario_revisions", "score_results", "score_runs", "sessions", "task_families")


def _session(seed, status, unit, *, age=0, family=None, latest=False, **participant):
    if participant:
        _, session = seed.participant(status, **participant)
    else:
        session = seed.session(seed.tenant, family or seed.family_id, seed.rubric_id)
    snapshot = {"case": {"content": EMAIL}, "flow_config": BINDING}
    if unit is not None:
        snapshot["scoring_unit"] = unit
    seed.conn.execute(
        text("UPDATE sessions SET status = :status, instrument_snapshot = CAST(:snapshot AS json), "
             "created_at = :created, updated_at = now() - :age WHERE id = :id"),
        {"status": status, "snapshot": json.dumps(snapshot), "created": LAUNCH + timedelta(seconds=int(latest)),
         "age": timedelta(days=age), "id": session},
    )
    return session


def _score(seed, session, *, label, mode, record, protocol="steps_v1"):
    seed.score_record(session)
    seed.conn.execute(text("UPDATE score_runs SET mode = :mode WHERE session_id = :session"),
                      {"mode": mode, "session": session})
    seed.conn.execute(
        text("UPDATE score_results SET rubric_version = :label, scoring_protocol = :protocol, "
             "session_record = CAST(:record AS json) WHERE session_id = :session"),
        {"label": label, "protocol": protocol, "record": json.dumps(record), "session": session},
    )


def _revision(seed, version, bundle):
    seed.conn.execute(
        text("INSERT INTO scenario_revisions (id, tenant_id, task_family_id, version, digest, bundle, "
             "actor_subject, created_at) VALUES (:id, :tenant, :family, :version, 'digest', :bundle, 'staff', :now)"),
        {"id": str(uuid4()), "tenant": seed.tenant, "family": seed.family_id, "version": version, "bundle": bundle,
         "now": seed.now},
    )


def _seed(conn, tenant_a, tenant_b):
    own, other = LibrarySeed(conn, tenant_a), LibrarySeed(conn, tenant_b)
    own.now = other.now = LAUNCH
    conn.execute(
        text("UPDATE task_families SET scoring_config = CAST(:unit AS json), flow_config = CAST(:flow AS json) "
             "WHERE id = :family"),
        {"unit": json.dumps(CURRENT), "flow": json.dumps(BINDING), "family": own.family_id},
    )
    empty_family = own.family(tenant_a, own.rubric_id)
    old, new = dict(OLD, unit_sha256=OLD_SHA), dict(CURRENT, unit_sha256=NEW_SHA)
    open_session = _session(own, "active", old, attempt=1)
    waiting = _session(own, "scored", old, attempt=1, age=3)
    linked = _session(own, "scored", old, attempt=1, age=8, latest=True)
    _session(own, "void", new, attempt=2, source=linked)
    _session(own, "void", old, attempt=1)
    _session(own, "active", new, attempt=2, source=waiting, preview=True)
    _session(own, "active", new, attempt=1, session_preview=True, latest=True)
    _session(own, "submitted", new, age=8)
    _session(own, "ready", None, family=empty_family)
    _session(other, "in_progress", dict(new, version_label=PRIVATE_LABEL), age=3)
    _session(other, "scored", dict(old, **{EMAIL: "\x00"}))
    foreign_link = _session(other, "void", old, attempt=2, source=open_session)
    own.participant(None, attempt=2, source=waiting)
    _score(own, waiting, label="sample_v1", mode="live", record={"pins": {"rubric_sha256": RUBRIC_SHA}})
    _score(own, linked, label="sample_v1", mode="lab_import", record={"pins": {"rubric_sha256": RUBRIC_SHA}})
    _score(other, foreign_link, label=PRIVATE_LABEL, mode="rescore", record={"pins": {"rubric_sha256": EMAIL}})
    _score(own, open_session, label="sample_v2", mode="fixture", record={}, protocol="legacy")
    _revision(own, 1, '{"scoring": {"version_label": "sample_v2"}}')
    _revision(own, 2, '{"scoring": {"version_label": "sample_v2"}}')
    _revision(own, 3, "{}")
    _revision(other, 1, json.dumps({"scoring": {"version_label": PRIVATE_LABEL}}))
    _revision(other, 2, "malformed " + EMAIL)
    return own.family_id, empty_family, other.family_id


def _digests(conn):
    return {
        table: conn.scalar(text(
            f"SELECT md5(string_agg(t::text, '|' ORDER BY t.id)) FROM public.{table} AS t"
        ))
        for table in TABLES
    }


def _notices(conn, body, lines=None):
    if lines is None:
        lines = []
    driver = conn.connection.driver_connection

    def collect(diagnostic):
        lines.append(diagnostic.message_primary)

    driver.add_notice_handler(collect)
    try:
        driver.execute(body, prepare=False)
    finally:
        driver.remove_notice_handler(collect)
    return lines


def _seeded_body(sql):
    # The surrounding repeatable-read transaction owns the seed writes and rollback.
    return sql.split("BEGIN;\n", 1)[1].rsplit("ROLLBACK;", 1)[0].replace(
        ", ISOLATION LEVEL REPEATABLE READ;", ";", 1
    )


def _coverage(lines):
    counts = {}
    for line in lines:
        if not line.startswith(PREFIX + "coverage "):
            continue
        match = re.fullmatch(r"unit-pin-census: coverage table=(\w+) counted=(\d+) estimate=(unknown|\d+)", line)
        assert match is not None, line
        table, counted, _ = match.groups()
        assert table not in counts
        counts[table] = int(counted)
    return counts


def _expected(tenant_a, tenant_b, family_a, empty, family_b):
    current = unit_sha256(CURRENT)
    tail = f" binding={BINDING_SHA} facts={FACTS_SHA}"

    def unit(tenant, family, source, version, status, label, sha, rubric, binding=tail):
        return (f"unit tenant={tenant} family={family} source={source} version={version} status={status} "
                f"label={label} sha={sha} rubric={rubric}{binding}")

    def pins(tenant, family, source, label, sha):
        key = f"pin tenant={tenant} family={family} source={source} label={label} sha={sha}"
        return [
            f"{key} file=study1-draft11.json pin={BASE_SHA}",
            f"{key} file=description-d13.derive.txt pin={DERIVE_SHA}",
            f"{key} file=unprintable pin=unprintable",
        ]

    def sessions(tenant, family, label, sha, preview, status, n=1, latest=LAUNCH_TEXT):
        return (f"sessions tenant={tenant} family={family} label={label} unit={sha} "
                f"preview={preview} status={status} n={n} newest_launch={latest}")

    return [
        unit(tenant_a, family_a, "family", 1, "published", "sample_v2", current, "unit-file"),
        unit(tenant_a, empty, "family", 1, "published", "no-unit", "-", "none", " binding=- facts=-"),
        unit(tenant_b, family_b, "family", 1, "published", "no-unit", "-", "none", " binding=- facts=-"),
        unit(tenant_a, family_a, "frozen", "-", "-", "sample_v1", OLD_SHA, "study1-draft13.json"),
        unit(tenant_a, family_a, "frozen", "-", "-", "sample_v2", NEW_SHA, "unit-file"),
        unit(tenant_b, family_b, "frozen", "-", "-", "unprintable", NEW_SHA, "unit-file"),
        unit(tenant_b, family_b, "frozen", "-", "-", "sample_v1", OLD_SHA, "study1-draft13.json"),
        *pins(tenant_a, family_a, "family", "sample_v2", current),
        *pins(tenant_a, family_a, "frozen", "sample_v2", NEW_SHA),
        *pins(tenant_b, family_b, "frozen", "unprintable", NEW_SHA),
        sessions(tenant_a, family_a, "sample_v1", OLD_SHA, "f", "active"),
        sessions(tenant_a, family_a, "sample_v1", OLD_SHA, "f", "scored", 2, LATER_TEXT),
        sessions(tenant_a, family_a, "sample_v1", OLD_SHA, "f", "void"),
        sessions(tenant_a, family_a, "sample_v2", NEW_SHA, "f", "void"),
        sessions(tenant_a, family_a, "sample_v2", NEW_SHA, "t", "active", 2, LATER_TEXT),
        sessions(tenant_a, family_a, "sample_v2", NEW_SHA, "f", "submitted"),
        sessions(tenant_a, empty, "no-unit", "-", "f", "ready"),
        sessions(tenant_b, family_b, "unprintable", NEW_SHA, "f", "in_progress"),
        sessions(tenant_b, family_b, "unreadable", "-", "f", "scored"),
        sessions(tenant_b, family_b, "sample_v1", OLD_SHA, "f", "void"),
        f"open tenant={tenant_a} label=sample_v1 unit={OLD_SHA} open=1 between=2 age<1d=1 age1-7d=1 age>7d=0",
        f"open tenant={tenant_a} label=sample_v2 unit={NEW_SHA} open=1 between=0 age<1d=0 age1-7d=0 age>7d=1",
        f"open tenant={tenant_a} label=no-unit unit=- open=1 between=0 age<1d=1 age1-7d=0 age>7d=0",
        f"open tenant={tenant_b} label=unprintable unit={NEW_SHA} open=1 between=0 age<1d=0 age1-7d=1 age>7d=0",
        f"records tenant={tenant_a} label=sample_v1 rubric={RUBRIC_SHA} mode=live n=1 newest={LAUNCH_TEXT}",
        f"records tenant={tenant_a} label=sample_v1 rubric={RUBRIC_SHA} mode=lab_import n=1 newest={LAUNCH_TEXT}",
        f"records tenant={tenant_b} label=unprintable rubric=unprintable mode=rescore n=1 newest={LAUNCH_TEXT}",
        f"revisions tenant={tenant_a} label=sample_v2 n=2 newest={LAUNCH_TEXT}",
        f"revisions tenant={tenant_a} label=no-unit n=1 newest={LAUNCH_TEXT}",
        f"revisions tenant={tenant_b} label=unprintable n=1 newest={LAUNCH_TEXT}",
        f"revisions tenant={tenant_b} label=unreadable n=1 newest={LAUNCH_TEXT}",
    ]


def test_unit_pin_census_exact_counts_under_forced_rls_and_no_writes(owner_engine, runtime_role_url):
    tenant_a, tenant_b = ("pins_" + uuid4().hex[:12] for _ in range(2))
    role = make_url(runtime_role_url).username
    sql = (ONE_SHOTS_DIR / FILE).read_text()
    body = _seeded_body(sql)
    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        baseline = _coverage(_notices(conn, sql))
    flags = text(
        "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE relname = ANY(:tables) ORDER BY relname"
    )
    with owner_engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn, conn.begin() as transaction:
        families = _seed(conn, tenant_a, tenant_b)
        outside = "unregistered_" + uuid4().hex[:12]
        seed = Seed(conn)
        rubric = seed.rubric()
        seed.session(outside, seed.family(outside, rubric), rubric)
        before = _digests(conn)
        rls = conn.execute(flags, {"tables": list(TABLES)}).all()
        assert len(rls) == len(TABLES) and all(enabled and forced for _, enabled, forced in rls)
        as_owner = _notices(conn, body)
        assert conn.scalar(text("SHOW transaction_read_only")) == "on"
        assert conn.scalar(text("SHOW transaction_isolation")) == "repeatable read"
        conn.exec_driver_sql(f'SET LOCAL ROLE "{role}"')
        conn.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true), "
                          "set_config('app.actor_type', '', true)"), {"tenant": tenant_b})
        assert conn.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one() == (
            False, False,
        )
        assert conn.scalar(text("SELECT count(*) FROM sessions")) == 3
        assert conn.scalar(text("SELECT count(*) FROM scenario_revisions")) == 0
        as_runtime = _notices(conn, body)
        assert conn.execute(flags, {"tables": list(TABLES)}).all() == rls
        conn.exec_driver_sql("RESET ROLE")
        assert _digests(conn) == before
        transaction.rollback()

    assert as_runtime == as_owner
    relevant = [line.removeprefix(PREFIX) for line in as_runtime if any(
        f"tenant={tenant} " in line for tenant in (tenant_a, tenant_b)
    )]
    assert Counter(relevant) == Counter(_expected(tenant_a, tenant_b, *families))
    assert all(EMAIL not in line and "Unsafe" not in line for line in as_runtime)
    assert all(f"tenant={outside} " not in line for line in as_runtime)
    seeded = dict(assessment_participants=9, scenario_revisions=5, score_results=4,
                  score_runs=4, sessions=12, task_families=3)
    assert baseline.keys() == seeded.keys()
    assert _coverage(as_runtime) == {table: baseline[table] + count for table, count in seeded.items()}


def test_unit_pin_census_timeout_withholds_row_text(owner_engine):
    tenant_a, tenant_b = ("pins_" + uuid4().hex[:12] for _ in range(2))
    sql = (ONE_SHOTS_DIR / FILE).read_text().replace("statement_timeout = '300s'", "statement_timeout = '100ms'", 1)
    lines = []
    with owner_engine.begin() as holder:
        # Keep the 100ms deadline deterministic even on a warm database.
        holder.exec_driver_sql("LOCK TABLE public.tenant_public_profiles IN ACCESS EXCLUSIVE MODE")
        with (pytest.raises(psycopg.errors.QueryCanceled) as error,
              owner_engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn,
              conn.begin()):
            _seed(conn, tenant_a, tenant_b)
            _notices(conn, _seeded_body(sql), lines)
    assert error.value.diag.message_primary == "unit-pin-census: failed SQLSTATE 57014"
    captured = [str(error.value), *lines]
    assert all(EMAIL not in line and "Unsafe" not in line for line in captured)
