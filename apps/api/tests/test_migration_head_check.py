from urllib.parse import quote

from alembic.script import ScriptDirectory
import pytest
from psycopg.conninfo import make_conninfo
from sqlalchemy.exc import OperationalError

from scripts import check_migration_head

from scripts.check_migration_head import migration_head_status

QUOTED_PASSWORD = "p'a\\ ss"
QUOTED_URL = make_conninfo(dbname=f"postgresql://owner:{QUOTED_PASSWORD}@db/test")


def test_repo_has_one_head_after_queue_indexes() -> None:
    assert check_migration_head.repo_heads() == {"20261225_0001_queue_indexes"}
    scripts = ScriptDirectory(str(check_migration_head.API_DIR / "alembic"))
    revisions = scripts.iterate_revisions("head", "20261111_0001_judge_checkpoints")
    assert [(revision.revision, revision.down_revision) for revision in revisions] == [
        ("20261225_0001_queue_indexes", "20261218_0001_result_per_run"),
        ("20261218_0001_result_per_run", "20261217_0001_tryout_keys"),
        ("20261217_0001_tryout_keys", "20261209_0003_dispatch_summary"),
        ("20261209_0003_dispatch_summary", "20261209_0002_job_attempt_rules"),
        ("20261209_0002_job_attempt_rules", "20261209_0001_job_status_checks"),
        ("20261209_0001_job_status_checks", "20261202_0001_query_indexes"),
        ("20261202_0001_query_indexes", "20261113_0001_call_metrics"),
        ("20261113_0001_call_metrics", "20261115_0001_score_promotions"),
        ("20261115_0001_score_promotions", "20261111_0001_judge_checkpoints"),
    ]


def test_migration_head_status_accepts_exact_repo_heads() -> None:
    status = migration_head_status({"head_a"}, {"head_a"})

    assert status.current is True
    assert status.reason == "database_at_repo_head"
    assert status.expected_heads == ["head_a"]
    assert status.database_versions == ["head_a"]


def test_migration_head_status_rejects_missing_database_version() -> None:
    status = migration_head_status({"head_a"}, set())

    assert status.current is False
    assert status.reason == "database_has_no_alembic_version"


def test_migration_head_status_rejects_drift_from_repo_head() -> None:
    status = migration_head_status({"head_b"}, {"head_a"})

    assert status.current is False
    assert status.reason == "database_not_at_repo_head"
    assert status.expected_heads == ["head_b"]
    assert status.database_versions == ["head_a"]


def test_main_reports_runtime_failure_without_traceback(monkeypatch, capsys) -> None:
    monkeypatch.setattr(check_migration_head, "load_local_runtime_env", lambda: None)
    monkeypatch.setattr(check_migration_head, "repo_heads", lambda: {"head_a"})
    monkeypatch.setattr(
        check_migration_head,
        "database_versions",
        lambda: (_ for _ in ()).throw(RuntimeError("could_not_read_alembic_version:ProgrammingError")),
    )

    assert check_migration_head.main() == 1
    captured = capsys.readouterr()

    assert "migration-head: FAIL reason=could_not_read_alembic_version:ProgrammingError" in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.parametrize("detail,password", [
    ("connection failed: too many clients already", "p@ss"),
    ("connection failed: postgresql+psycopg://owner:p%40ss@db/test password='p@ss'", "p@ss"),
    ('connection failed: password="injected secret" postgresql://owner@db/test', "p@ss"),
    pytest.param(
        f"connection failed: wrapper({make_conninfo(user='owner', password=QUOTED_PASSWORD, host='db')}); refused",
        "p@ss",
        id="escaped-conninfo",
    ),
    pytest.param(
        f"connection failed: wrapper({make_conninfo(user='owner', password=QUOTED_PASSWORD, host='db')!r}); refused",
        "p@ss",
        id="escaped-wrapped-conninfo",
    ),
    pytest.param(f"connection failed: wrapper({QUOTED_URL}); refused", "p@ss", id="escaped-conninfo-url"),
    pytest.param(f"connection failed: wrapper({QUOTED_URL!r}); refused", "p@ss", id="escaped-wrapped-conninfo-url"),
    pytest.param(
        f"connection failed: wrapper({QUOTED_URL.removeprefix('dbname=')}); refused",
        "p@ss",
        id="escaped-quoted-url",
    ),
    pytest.param("connection failed: password=has space secret", "has space secret", id="known-unquoted-spaces"),
    pytest.param("connection failed: password='tail secret", "tail secret", id="known-unclosed-quote"),
    pytest.param("connection failed: postgresql://owner:open sesame@db/x", "open sesame", id="known-url-space"),
    pytest.param("connection failed: postgresql://owner:it'ssecret@db/x", "it'ssecret", id="known-url-quote"),
    pytest.param("connection failed: postgresql://owner:multi\nline@db/x", "multi\nline", id="known-url-newline"),
    pytest.param(
        f"connection failed: wrapper({quote(QUOTED_PASSWORD, safe='')})", QUOTED_PASSWORD,
        id="known-percent-encoded",
    ),
])
def test_main_reports_database_exception_text_without_credentials(monkeypatch, capsys, detail, password) -> None:
    url = f"postgresql+psycopg://owner:{quote(password, safe='')}@db/test"
    disposed = []

    class BrokenEngine:
        def connect(self):
            raise OperationalError(None, None, Exception(detail))

        def dispose(self):
            disposed.append(True)

    monkeypatch.setattr(check_migration_head, "load_local_runtime_env", lambda: None)
    monkeypatch.setattr(check_migration_head, "repo_heads", lambda: {"head_a"})
    monkeypatch.setattr(check_migration_head, "_database_url", lambda: url)
    monkeypatch.setattr(check_migration_head, "create_engine", lambda *args, **kwargs: BrokenEngine())
    monkeypatch.setenv("AIW_DATABASE_OWNER_PASSWORD", "injected secret")

    assert check_migration_head.main() == 1
    error = capsys.readouterr().err
    prefix = "migration-head: FAIL reason=could_not_read_alembic_version:OperationalError: connection failed:"
    assert error.startswith(prefix)
    if "too many clients" in detail:
        assert "too many clients already" in error
    assert all(secret not in error for secret in (url, "p@ss", "p%40ss", "injected secret", "://"))
    for secret in (password, quote(password, safe="")):
        assert all(secret[index:index + 3] not in error[len(prefix):] for index in range(len(secret) - 2))
    escaped = make_conninfo(password=QUOTED_PASSWORD).removeprefix("password=")[1:-1]
    for password in (QUOTED_PASSWORD, escaped):
        assert all(password[index:index + 3] not in error for index in range(len(password) - 2))
    assert "Traceback" not in error
    assert disposed == [True]
