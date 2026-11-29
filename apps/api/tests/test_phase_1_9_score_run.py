"""Phase 1.9 — ScoreRun provenance service."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from helpers import ensure_session
from app.db.session import SessionLocal
from app.models.instruments import RubricModel, TaskFamilyModel
from app.models.entities import ScoreRunModel
from app.models.sessions import SessionModel
from app.services.evaluation_job_support import _score_run_lineage
from app.services.instrument_snapshot import InstrumentSnapshotError
from app.services.org_directory import ensure_organization
from app.services.platform_templates import DATA_ANALYST_TEMPLATE_ID
from app.repositories.runtime import case_repository
from app.services.score_run import (
    RubricProvenance,
    complete_score_run,
    get_current_score_run,
    record_score_run,
)


@pytest.fixture(autouse=True)
def _seed_sessions(client):
    """SQLite now enforces the score_runs -> sessions composite FK (WS10 A3);
    seed the fabricated session ids these tests record runs against so the FK
    resolves. The ``client`` dependency runs the per-test DB wipe first."""
    ensure_session("sess_1", tenant_id="tenant_a", status="scored")
    ensure_session("sess_current", tenant_id="tenant_a", status="scored")


def _rubric(
    *,
    rubric_record_id: str = "r1",
    version: str = "1.0",
    owner: str | None = None,
) -> RubricProvenance:
    return RubricProvenance(
        rubric_record_id=rubric_record_id,
        version=version,
        owner_tenant_id=owner,
    )


def _load_family_pinned_rubric(*, owner_tenant_id: str | None):
    """Persist and reload the exact rubric row pinned by ``sess_1``'s family."""
    rubric_id = str(uuid4())
    with SessionLocal() as db:
        session = db.get(SessionModel, "sess_1")
        assert session is not None
        task_family = db.get(TaskFamilyModel, session.task_family_id)
        assert task_family is not None
        db.add(
            RubricModel(
                id=rubric_id,
                owner_tenant_id=owner_tenant_id,
                dimensions=[],
                failure_modes=[],
                version="fixture-v2",
            )
        )
        task_family.rubric_id = rubric_id
        task_family_id = task_family.id
        db.commit()

    loaded_task_family = case_repository.get_task_family(UUID(task_family_id))
    assert loaded_task_family is not None
    loaded_rubric = case_repository.get_rubric(loaded_task_family.rubric_id)
    assert loaded_rubric is not None
    return loaded_task_family, loaded_rubric


def test_record_inserts_first_run(client) -> None:
    payload = record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.2.0",
        rubric=_rubric(),
    )
    assert payload["tenant_id"] == "tenant_a"
    assert payload["session_id"] == "sess_1"
    assert payload["rubric_record_id"] == "r1"
    assert payload["is_current"] is True
    assert payload["reviewer_key_present"] is False


def test_score_run_records_reviewer_key_presence_explicitly(client) -> None:
    payload = record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.13.0",
        rubric=_rubric(),
        reviewer_key_present=True,
    )

    assert payload["reviewer_key_present"] is True
    with SessionLocal() as db:
        row = db.get(ScoreRunModel, payload["id"])
        assert row is not None
        assert row.reviewer_key_present is True


def test_record_carries_assessment_template_lineage(client) -> None:
    payload = record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.2.0",
        rubric=_rubric(),
        assessment_template_id=DATA_ANALYST_TEMPLATE_ID,
    )

    assert payload["assessment_template_id"] == DATA_ANALYST_TEMPLATE_ID
    assert "prompt_pack_version" not in payload
    assert ScoreRunModel.__table__.c.assessment_template_id.type.length == 128
    assert "prompt_pack_version" not in ScoreRunModel.__table__.c


def test_score_run_lineage_records_global_family_pinned_rubric(client) -> None:
    _, rubric = _load_family_pinned_rubric(owner_tenant_id=None)
    resolved, assessment_template_id = _score_run_lineage(
        rubric=rubric,
        instrument_snapshot={
            "assessment_template_id": DATA_ANALYST_TEMPLATE_ID,
            "rubric": {"owner_tenant_id": None},
        },
        template_id=None,
    )
    payload = record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.2.0",
        rubric=resolved,
    )

    assert assessment_template_id == DATA_ANALYST_TEMPLATE_ID
    assert resolved.rubric_record_id == str(rubric.id)
    assert resolved.version == rubric.version
    assert resolved.owner_tenant_id is None
    assert payload["rubric_owner_tenant_id"] is None


def test_score_run_lineage_records_tenant_private_family_pinned_rubric(client) -> None:
    _, rubric = _load_family_pinned_rubric(owner_tenant_id="tenant_a")
    resolved, _ = _score_run_lineage(
        rubric=rubric,
        instrument_snapshot={"rubric": {"owner_tenant_id": "tenant_a"}},
        template_id=None,
    )
    payload = record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.2.0",
        rubric=resolved,
    )

    assert resolved.rubric_record_id == str(rubric.id)
    assert resolved.version == rubric.version
    assert resolved.owner_tenant_id == "tenant_a"
    assert payload["rubric_owner_tenant_id"] == "tenant_a"


def test_score_run_lineage_rejects_requested_template_when_snapshot_freezes_none(
    client,
) -> None:
    _, rubric = _load_family_pinned_rubric(owner_tenant_id="tenant_a")

    with pytest.raises(
        InstrumentSnapshotError,
        match="score_template_id_mismatch_frozen_instrument",
    ):
        _score_run_lineage(
            rubric=rubric,
            instrument_snapshot={
                "assessment_template_id": None,
                "rubric": {"owner_tenant_id": "tenant_a"},
            },
            template_id="tpl_mutable_request_override",
        )


def test_score_run_lineage_accepts_frozen_none_when_request_also_omits_template(
    client,
) -> None:
    _, rubric = _load_family_pinned_rubric(owner_tenant_id="tenant_a")

    _, assessment_template_id = _score_run_lineage(
        rubric=rubric,
        instrument_snapshot={
            "assessment_template_id": None,
            "rubric": {"owner_tenant_id": "tenant_a"},
        },
        template_id=None,
    )

    assert assessment_template_id is None


def test_record_with_same_tuple_inserts_new_row_and_demotes_prior(client) -> None:
    """WS10 A3: re-scoring appends a new attempt rather than overwriting.

    (Replaces the pre-A3 ``updates_in_place`` expectation — the spec sanctions
    always-insert; ADR 0006 extended by ADR 0012 D25.)
    """
    first = record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.2.0",
        rubric=_rubric(),
    )
    second = record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.2.0",
        rubric=_rubric(),
    )
    assert first["id"] != second["id"]
    assert second["is_current"] is True

    with SessionLocal() as db:
        rows = (
            db.execute(
                select(ScoreRunModel)
                .where(ScoreRunModel.session_id == "sess_1")
                .order_by(ScoreRunModel.created_at.asc())
            )
            .scalars()
            .all()
        )
    assert len(rows) == 2
    assert {r.id for r in rows} == {first["id"], second["id"]}
    by_id = {r.id: r for r in rows}
    assert by_id[first["id"]].is_current is False
    assert by_id[second["id"]].is_current is True


def test_record_running_attempt_does_not_flip_prior_current(client) -> None:
    """A running attempt (is_current=False) must not displace the current run."""
    completed = record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.2.0",
        rubric=_rubric(),
    )
    running = record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    assert running["status"] == "running"
    assert running["is_current"] is False
    current = get_current_score_run(tenant_id="tenant_a", session_id="sess_1")
    assert current is not None
    assert current["id"] == completed["id"]




def test_complete_score_run_flips_current_and_sets_provenance(client) -> None:
    prior = record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.2.0",
        rubric=_rubric(),
    )
    running = record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    completed = complete_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        run_id=running["id"],
        status="completed",
        model_id_served="gpt-served",
    )
    assert completed["status"] == "completed"
    assert completed["is_current"] is True
    assert completed["model_id_served"] == "gpt-served"

    current = get_current_score_run(tenant_id="tenant_a", session_id="sess_1")
    assert current is not None
    assert current["id"] == running["id"]

    with SessionLocal() as db:
        prior_row = db.execute(
            select(ScoreRunModel).where(ScoreRunModel.id == prior["id"])
        ).scalar_one()
    assert prior_row.is_current is False


def test_failed_attempt_keeps_prior_current(client) -> None:
    completed = record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.2.0",
        rubric=_rubric(),
    )
    running = record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    failed = complete_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        run_id=running["id"],
        status="failed",
    )
    assert failed["status"] == "failed"
    assert failed["is_current"] is False

    current = get_current_score_run(tenant_id="tenant_a", session_id="sess_1")
    assert current is not None
    assert current["id"] == completed["id"]






def test_record_preserves_tenant_isolation(client) -> None:
    """A run for tenant B does not flip is_current on tenant A's row."""
    # ``sessions.id`` is a global PK, so the composite (tenant, session) FK
    # cannot resolve two tenants against one shared id — tenant B uses its own.
    ensure_organization("tenant_b")
    ensure_session("sess_b", tenant_id="tenant_b", status="scored")
    record_score_run(
        tenant_id="tenant_a",
        session_id="sess_1",
        scorer_version="0.2.0",
        rubric=_rubric(),
    )
    record_score_run(
        tenant_id="tenant_b",
        session_id="sess_b",
        scorer_version="0.2.0",
        rubric=_rubric(),
    )
    a = get_current_score_run(tenant_id="tenant_a", session_id="sess_1")
    b = get_current_score_run(tenant_id="tenant_b", session_id="sess_b")
    assert a is not None and a["is_current"] is True
    assert b is not None and b["is_current"] is True


def test_one_current_run_per_session_is_enforced_on_sqlite(client) -> None:
    """SQLite create_all mirrors Postgres' uq_score_runs_current_per_session
    partial unique index (WS10 A3 review finding 7)."""

    def _current_run(run_id: str) -> ScoreRunModel:
        return ScoreRunModel(
            id=run_id,
            tenant_id="tenant_a",
            session_id="sess_current",
            scorer_version="0.2.0",
            rubric_record_id="r1",
            rubric_version="1.0",
            status="completed",
            is_current=True,
            created_at=datetime.now(timezone.utc),
        )

    with SessionLocal() as db:
        db.add(_current_run("run-1"))
        db.commit()

    with SessionLocal() as db:
        db.add(_current_run("run-2"))
        with pytest.raises(IntegrityError):
            db.commit()

    index_names = {index.name for index in ScoreRunModel.__table__.indexes}
    assert "uq_score_runs_current_per_session" in index_names
    partial = next(
        index for index in ScoreRunModel.__table__.indexes
        if index.name == "uq_score_runs_current_per_session"
    )
    assert partial.unique is True
