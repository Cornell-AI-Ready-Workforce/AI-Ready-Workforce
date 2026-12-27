import json
import os
import secrets
import socket
from unittest.mock import Mock
from urllib.parse import urlparse, urlunparse

collect_ignore = ["private"]

# ---------------------------------------------------------------------------
# Postgres-only test harness (modernization slice F).
#
# The backend suite runs against ephemeral Postgres databases, one per xdist
# worker (single-process runs get one). Each worker computes its own database
# name at import time, pins ``AIW_DATABASE_URL`` to it before any app module is
# imported (so the module-level engine in ``app.db.session`` binds correctly).
# Workers and serial runs create their database under a shared admin-database
# lock. The first worker migrates; later workers clone its empty schema. The
# xdist controller reclaims stale DBs and drops the clone source.
# ``pytest_unconfigure`` drops each worker or serial database.
#
# The connecting role is the server owner (a superuser on the dev container),
# which is RLS-transparent — matching the suite's historical no-RLS behavior on
# SQLite. Forced RLS and cross-tenant isolation are the tenancy suite's gate
# (``apps/api/tests_tenancy_postgres``), not this one. The startup probe refuses
# a privileged role, so it is skipped here exactly as migrations skip it.
# ---------------------------------------------------------------------------

_ADMIN_URL_ENV = "AIW_TEST_ADMIN_URL"
_DEFAULT_ADMIN_URL = "postgresql+psycopg://aiw:aiw@localhost:5433/aiw_demo"
_REQUIRE_DB_ENV = "AIW_TEST_REQUIRE_DB"

_WORKER_ID = os.environ.get("PYTEST_XDIST_WORKER", "main")
_ADMIN_URL = os.environ.get(_ADMIN_URL_ENV, _DEFAULT_ADMIN_URL)
# The owning pid is embedded so a later run can reclaim databases orphaned by a
# crashed/killed run (see reclaim_stale_databases); pid liveness is the
# ownership signal, so a live concurrent run's databases are never touched.
_DB_NAME = f"aiw_test_{_WORKER_ID}_{os.getpid()}_{secrets.token_hex(4)}"
_RUN_TEMPLATE = f"aiw_test_template_{os.getpid()}_{secrets.token_hex(4)}"


def _replace_database(url: str, database: str) -> str:
    parsed = urlparse(url)
    return urlunparse(parsed._replace(path=f"/{database}"))


def _redacted_admin_url() -> str:
    parsed = urlparse(_ADMIN_URL)
    if parsed.password is None:
        return _ADMIN_URL
    host = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port else ""
    user = f"{parsed.username}:***@" if parsed.username else "***@"
    return urlunparse(parsed._replace(netloc=f"{user}{host}{port}"))


_EPHEMERAL_DATABASE_URL = _replace_database(_ADMIN_URL, _DB_NAME)

# Pin the ephemeral URL and skip the runtime-role probe before importing any app
# module (the engine and Settings are constructed at import time).
os.environ["AIW_DATABASE_URL"] = _EPHEMERAL_DATABASE_URL
os.environ["AIW_SKIP_STARTUP_PROBE"] = "true"
# litellm's import runs load_dotenv() in DEV mode, leaking the repo root .env /
# apps/api/.env into this process and making AIW_* defaults flaky. PRODUCTION
# is litellm's switch to skip dotenv loading; must precede any app import.
os.environ["LITELLM_MODE"] = "PRODUCTION"
os.environ.setdefault("AIW_AUTH_BOOTSTRAP_TOKEN", "aiw-bootstrap-dev")
os.environ.setdefault("AIW_ASSESSMENT_TOKEN_SECRET", "a" * 64)
os.environ["AIW_JWT_SIGNING_KEYS"] = json.dumps({"v1": "b" * 64})
os.environ.setdefault("AIW_PLATFORM_OPERATOR_EMAILS", '["operator@cornell.edu"]')
os.environ.setdefault("AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN", "cornell.edu")
os.environ.setdefault("AIW_PLATFORM_OPERATOR_PASSWORD", "operator-password-test")
os.environ.setdefault("AIW_MODEL_PROVIDER", "litellm")
os.environ.setdefault("AIW_LITELLM_BASE_URL", "https://litellm.local/v1")
os.environ.setdefault("AIW_LITELLM_API_KEY", "sk-test")
os.environ.setdefault("AIW_SESSION_EXECUTOR_BACKEND", "local_subprocess")
os.environ.setdefault("AIW_EMAIL_PROVIDER", "resend")
os.environ.setdefault("AIW_APP_BASE_URL", "http://localhost:3024")

from database_bootstrap import (
    bootstrap_connection,
    create_migrated_database,
    drop_database,
    drop_run_template,
    migrate,
    migrated_template,
    reclaim_stale_databases,
    wipe_tables,
)
from fastapi.testclient import TestClient
import pytest

from app.core.security import issue_access_token
from app.main import app
from app.providers.model_catalog import (
    CatalogSnapshot,
    DEFAULT_MODEL_BY_AGENT,
    SUPPORTED_MODEL_IDS,
    clear_model_catalog_cache,
    required_model_ids,
)
from app.providers.smoke_provider import (
    _rubric_request_spec,
    _smoke_rubric_dimensions_json,
    _smoke_variant_briefs_json,
    _variant_request_spec,
)


def _db_required() -> bool:
    return os.environ.get(_REQUIRE_DB_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _postgres_reachable(url: str) -> bool:
    parsed = urlparse(url)
    try:
        with socket.create_connection((parsed.hostname or "localhost", parsed.port or 5432), timeout=1):
            return True
    except OSError:
        return False


# Set when Postgres is unreachable and not required — every test then skips with
# a clear reason instead of erroring on a dead connection (mirrors the tenancy
# suite's dev-friendly skip; CI sets AIW_TEST_REQUIRE_DB to make it a hard fail).
_SKIP_REASON: str | None = None
_DB_CREATED = False


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node) -> None:
    node.workerinput["run_template"] = _RUN_TEMPLATE


def pytest_configure(config: pytest.Config) -> None:
    global _SKIP_REASON, _DB_CREATED
    if hasattr(config, "workerinput") and "run_template" not in config.workerinput:
        pytest.fail("xdist started before database setup. Run pytest -n 4 apps/api/tests", pytrace=False)
    if not _postgres_reachable(_ADMIN_URL):
        reason = (
            f"Postgres unreachable at {_redacted_admin_url()!r}. Start the dev container "
            f"(aiw-demo-postgres on :5433) or override {_ADMIN_URL_ENV}."
        )
        if _db_required():
            raise RuntimeError(
                f"{reason} ({_REQUIRE_DB_ENV} is set, so an unavailable test DB is a hard failure)"
            )
        _SKIP_REASON = reason
        return

    with bootstrap_connection(_ADMIN_URL) as conn:
        if not hasattr(config, "workerinput"):
            reclaim_stale_databases(conn)
            if config.getoption("numprocesses", default=None):
                # The controller coordinates workers; it never runs test bodies.
                return
        # Set first, so pytest_unconfigure also drops a database whose migration failed.
        _DB_CREATED = True
        template = config.workerinput["run_template"] if hasattr(config, "workerinput") else None
        create_migrated_database(conn, _DB_NAME, lambda: migrate(_EPHEMERAL_DATABASE_URL, "head"), template)


def pytest_unconfigure(config: pytest.Config) -> None:
    if not _DB_CREATED:
        if _SKIP_REASON is None and not hasattr(config, "workerinput"):
            with bootstrap_connection(_ADMIN_URL) as conn:
                drop_run_template(conn, _RUN_TEMPLATE)
        return
    from app.db.session import engine as _shared_engine

    _shared_engine.dispose()
    drop_database(_ADMIN_URL, _DB_NAME)


def pytest_collection_modifyitems(config: pytest.Config, items: list) -> None:
    if _SKIP_REASON is None:
        return
    marker = pytest.mark.skip(reason=_SKIP_REASON)
    for item in items:
        item.add_marker(marker)


@pytest.fixture(scope="session")
def predecessor_template():
    """One empty database per process at the ``plane`` fixture's revision, for cloning."""
    from rubric_backfill_fixtures import PREDECESSOR

    with migrated_template(_ADMIN_URL, PREDECESSOR) as template:
        yield template


@pytest.fixture(autouse=True)
def migration_sleep(monkeypatch):
    sleep = Mock(return_value=None)
    monkeypatch.setattr("app.services.tenant_migration.sleep", sleep)
    return sleep


@pytest.fixture()
def client() -> TestClient:
    from app.db.tenant_config import clear_tenant_isolation_cache

    clear_tenant_isolation_cache()
    from app.db.session import engine as _engine
    from app.db.base import Base as _Base

    wipe_tables(_engine, _Base.metadata)
    from app.services.org_directory import ensure_organization as _ensure_organization

    _ensure_organization("tenant_a", slug="tenant-a", name="Tenant A")
    # Isolate the per-IP rate-limit window between tests (the TestClient reuses
    # one client host, so counts would otherwise accumulate across tests).
    from app.core.rate_limit import get_rate_limit_store as _get_rl_store

    _rl_store = _get_rl_store()
    if hasattr(_rl_store, "reset"):
        _rl_store.reset()
    return TestClient(app)


@pytest.fixture(autouse=True)
def litellm_mocks(monkeypatch):
    clear_model_catalog_cache()
    snapshot = CatalogSnapshot(
        required_models=required_model_ids(),
        supported_models=SUPPORTED_MODEL_IDS,
        available_models=frozenset(SUPPORTED_MODEL_IDS),
        resolved_models_by_supported={
            model_id: model_id for model_id in SUPPORTED_MODEL_IDS
        },
        missing_required_models=(),
        defaults_by_agent=DEFAULT_MODEL_BY_AGENT,
    )

    monkeypatch.setattr("app.providers.model_catalog.get_model_catalog_snapshot", lambda: snapshot)
    monkeypatch.setattr("app.providers.litellm_provider.get_model_catalog_snapshot", lambda: snapshot)

    def _fake_completion(**kwargs):
        messages = kwargs.get("messages") or []
        content = ""
        if isinstance(messages, list) and messages:
            for message in reversed(messages):
                if isinstance(message, dict):
                    content = str(message.get("content", ""))
                    if content.strip():
                        break
        if kwargs.get("response_format", {}).get("json_schema", {}).get("name") == "judgment_annotations":
            return {"choices": [{"message": {"content": '{"annotations": []}'}}]}
        if "PRIMARY_AF_HIGHLIGHTS_JSON:" in content:
            pointers = json.loads(next(line.split(":", 1)[1] for line in content.splitlines() if line.startswith("EVIDENCE_POINTERS_JSON:")))
            return {"choices": [{"message": {"content": json.dumps({
                "uptake": "partly", "line_verdicts": ["partly"], "rationale": "The current record contains a candidate response.",
                "evidence_refs": [{**pointers[0], "detail": "Current recorded evidence."}],
            })}}]}
        if "You judge Adaptive Flexibility:" in content:
            prompt_lines = content.splitlines()
            prior_pointers = json.loads(
                next(
                    line.split(":", 1)[1].strip()
                    for line in prompt_lines
                    if line.startswith("PRIOR_EVIDENCE_POINTERS_JSON:")
                )
            )
            current_pointers = json.loads(
                next(
                    line.split(":", 1)[1].strip()
                    for line in prompt_lines
                    if line.startswith("EVIDENCE_POINTERS_JSON:")
                )
            )
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "status": "observed",
                                    "key": "adaptive_flexibility",
                                    "score": 4,
                                    "anchor_score": 4,
                                    "adjustment": 0,
                                    "adjustment_reason": "The evidence matches the selected anchor.",
                                    "rationale": (
                                        "source_artifact_open_count increased from the prior task."
                                    ),
                                    "candidate_strength": (
                                        "You checked source material before using the assistant's work this time."
                                    ),
                                    "highlights": [
                                        "You opened no source before; this time you checked a source before drafting.",
                                        "You used the first response before; this time you checked it before use.",
                                    ],
                                    "failure_modes_matched": [],
                                    "confidence": 0.82,
                                    "evidence_refs": [
                                        {
                                            "source": pointer["source"],
                                            "pointer_id": pointer["pointer_id"],
                                            "source_hash": pointer["source_hash"],
                                            "detail": "Test evaluator cited the task record.",
                                        }
                                        for pointer in (
                                            prior_pointers[0],
                                            current_pointers[0],
                                        )
                                    ],
                                    "opportunity_status": None,
                                    "not_observed_reason": None,
                                }
                            )
                        }
                    }
                ]
            }
        if "TARGET_DIMENSION_KEY:" in content and "EVIDENCE_POINTERS_JSON:" in content:
            target_key = "unknown"
            evidence_pointers = []
            objective_metrics = {}
            for line in content.splitlines():
                if line.startswith("TARGET_DIMENSION_KEY:"):
                    target_key = line.split(":", 1)[1].strip() or target_key
                elif line.startswith("EVIDENCE_POINTERS_JSON:"):
                    evidence_pointers = json.loads(line.split(":", 1)[1].strip())
                elif line.startswith("OBJECTIVE_METRICS_JSON:"):
                    objective_metrics = json.loads(line.split(":", 1)[1].strip())
            evidence_pointer = None
            if target_key in {"discernment", "diligence"}:
                evidence_pointer = next(
                    (
                        pointer
                        for pointer in evidence_pointers
                        if pointer.get("source") == "session_event"
                    ),
                    None,
                )
                if evidence_pointer is None:
                    evidence_pointer = next(
                        (
                            pointer
                            for pointer in evidence_pointers
                            if pointer.get("source") == "objective_metric"
                            and isinstance(pointer.get("pointer_id"), str)
                            and objective_metrics.get(
                                pointer["pointer_id"].removeprefix("metric:"),
                                0,
                            )
                        ),
                        None,
                    )
            if evidence_pointer is None:
                evidence_pointer = next(
                    (
                        pointer
                        for pointer in evidence_pointers
                        if pointer.get("source") == "candidate_response"
                    ),
                    evidence_pointers[0],
                )
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "status": "observed",
                                    "key": target_key,
                                    "score": 4,
                                    "anchor_score": 4,
                                    "adjustment": 0,
                                    "adjustment_reason": "The evidence matches the selected anchor.",
                                    "rationale": f"Test evaluator observed sufficient evidence for {target_key}.",
                                    **({"strength_action_ids": []} if target_key in {"delegation", "description", "discernment", "diligence", "deliver"} else {"candidate_strength": "You completed an observable evidence check before submitting your response."}),
                                    "failure_modes_matched": [],
                                    "confidence": 0.82,
                                    "evidence_refs": [
                                        {
                                            "source": evidence_pointer["source"],
                                            "pointer_id": evidence_pointer["pointer_id"],
                                            "source_hash": evidence_pointer["source_hash"],
                                            "detail": "Test evaluator cited resolvable candidate evidence.",
                                        }
                                    ],
                                }
                            )
                        }
                    }
                ]
            }
        if "overall_score and overall_confidence must be numbers from 0 to 1." in content:
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "overall_score": 0.74,
                                    "overall_confidence": 0.82,
                                    "consistency_flags": [],
                                    "narrative_summary": "Test evaluator produced a schema-valid holistic summary.",
                                    "suggestions": ["Review observed evidence before final use."],
                                }
                            )
                        }
                    }
                ]
            }
        if "exactly three string keys: strengths, where_to_grow" in content:
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "strengths": "You kept the work focused and evidence-led.",
                                    "where_to_grow": "Give clearer context before delegating.",
                                    "practice_this_month": "Set acceptance criteria for one AI-assisted task each week.",
                                }
                            )
                        }
                    }
                ]
            }
        if "RUBRIC_REQUEST_SPEC_JSON:" in content:
            spec = _rubric_request_spec(content)
            if spec is not None:
                return {
                    "choices": [
                        {"message": {"content": _smoke_rubric_dimensions_json(spec)}}
                    ]
                }
        if "REQUEST_SPEC_JSON:" in content:
            spec = _variant_request_spec(content)
            if spec is not None:
                return {"choices": [{"message": {"content": _smoke_variant_briefs_json(spec)}}]}
        return {"choices": [{"message": {"content": content}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", _fake_completion)


@pytest.fixture()
def admin_headers() -> dict[str, str]:
    from app.services.org_directory import ensure_user, ensure_membership
    ensure_user("admin_1", email="admin_1@fixtures.test")
    ensure_membership(organization_id="tenant_a", user_id="admin_1", role="admin")
    token = issue_access_token(
        role="admin", user_id="admin_1", tenant_id="tenant_a"
    ).access_token
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def operator_headers(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/v1/auth/operator-token",
        json={
            "email": "operator@cornell.edu",
            "password": "operator-password-test",
        },
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture()
def hiring_specialist_headers() -> dict[str, str]:
    from app.services.org_directory import ensure_user, ensure_membership
    ensure_user("hiring_specialist_1", email="hiring_specialist_1@fixtures.test")
    ensure_membership(organization_id="tenant_a", user_id="hiring_specialist_1", role="hiring_specialist")
    token = issue_access_token(
        role="hiring_specialist", user_id="hiring_specialist_1", tenant_id="tenant_a"
    ).access_token
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def reviewer_headers(hiring_specialist_headers: dict[str, str]) -> dict[str, str]:
    return dict(hiring_specialist_headers)


@pytest.fixture()
def candidate_headers() -> dict[str, str]:
    token = issue_access_token(
        role="candidate", user_id="candidate_1", tenant_id="tenant_a"
    ).access_token
    return {"Authorization": f"Bearer {token}"}
