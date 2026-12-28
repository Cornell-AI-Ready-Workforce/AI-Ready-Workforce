from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Iterable
from uuid import UUID

from sqlalchemy import Select, select

from app.models.sessions import SessionModel
from app.repositories.sql_store import SQLStore
from app.repositories.score_materialization import ScoreMaterializationRepository
from app.repositories import session_reads
from app.repositories.session_writes import (
    SessionTransition, record_notice_delivered, set_policy_value, submit_transition,
    transition_session_status,
)
from app.repositories.session_insert import insert_session
from app.repositories.session_instrument_write import frozen_instrument_values
from app.repositories.family_content import FamilyContent, load_family_content
from app.events import build_stream_events
from app.schemas.intake import (
    BusinessContextPack,
)
from app.schemas.cases import (
    CaseSpec,
)
from app.schemas.contracts import (
    EmployerSessionView,
    Report,
    ReviewQueueItem,
    ScoreResult,
)
from app.schemas.sessions import (
    Session,
)
from app.schemas.source_packs import (
    SourcePack,
)
from app.schemas.task_families import (
    TaskFamily,
    task_family_row,
)
from app.schemas.sessions import EventItem
from app.schemas.staff_reads import ServingReportSummary
from app.schemas.score_protocols import refuse_retired_protocol, stored_scoring_protocol
from app.schemas.cases import Rubric
from app.services.scoring import (
    assert_report_evaluator_conformance,
    assert_evaluator_conformance,
)


class SQLAlchemyCaseRepository:
    def __init__(self, store: SQLStore) -> None:
        self._store = store

    def save_case(self, case: CaseSpec) -> CaseSpec:
        self._store.cases[case.id] = case.model_dump(mode="json")
        return case

    def get_case(self, case_id: UUID) -> CaseSpec | None:
        payload = self._store.cases.get(case_id)
        if payload is None:
            return None
        return CaseSpec.model_validate(payload)

    def list_cases(self, tenant_id: str) -> list[CaseSpec]:
        return [
            CaseSpec.model_validate(payload)
            for payload in self._store.cases.values_where(tenant_id=tenant_id)
            if payload["tenant_id"] == tenant_id
        ]

    def save_task_family(self, task_family: TaskFamily) -> TaskFamily:
        self._store.task_families[task_family.id] = task_family_row(task_family)
        return task_family

    def get_task_family(self, task_family_id: UUID) -> TaskFamily | None:
        payload = self._store.task_families.get(task_family_id)
        if payload is None:
            return None
        return TaskFamily.model_validate(payload)

    def get_family_content(self, family_id: UUID, *, tenant_id: str) -> FamilyContent | None:
        with self._store._tenant_session_factory() as db:
            if db.get_bind().dialect.name == "postgresql":
                db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            return load_family_content(self._store, db, family_id, tenant_id=tenant_id)

    def list_task_families(self, tenant_id: str, limit: int | None = None) -> list[TaskFamily]:
        return [
            TaskFamily.model_validate(payload)
            for payload in self._store.task_families.values_for_tenant(tenant_id, limit=limit)
        ]

    def save_rubric(self, rubric: Rubric, *, owner_tenant_id: str) -> Rubric:
        if not isinstance(owner_tenant_id, str) or not owner_tenant_id.strip():
            raise ValueError("rubric_owner_tenant_required")
        self._store.rubrics[rubric.id] = {
            **rubric.model_dump(mode="json"), "owner_tenant_id": owner_tenant_id,
        }
        return rubric

    def get_rubric(self, rubric_id: UUID) -> Rubric | None:
        payload = self._store.rubrics.get(rubric_id)
        if payload is None:
            return None
        return Rubric.model_validate(payload)

    def case_for_task_family(self, task_family_id: UUID) -> CaseSpec | None:
        task_family_payload = self._store.task_families.get(task_family_id)
        if task_family_payload is None:
            return None
        case_payload = self._store.cases.get(UUID(task_family_payload["case_id"]))
        if case_payload is None:
            return None
        return CaseSpec.model_validate(case_payload)


class SQLAlchemySessionRepository:
    def __init__(self, store: SQLStore) -> None:
        self._store = store

    def save_session(
        self,
        session: Session,
        *,
        expected_statuses: frozenset[str] | None = None,
    ) -> Session:
        """Insert a session, void one, or rewrite a stored row from a whole snapshot.

        A status change goes through transition_session_status from the locked status. A void writes only
        status and updated_at, and nothing over a void row, so a revoke that read the row before score
        finalize cannot restore the final_response that finalize cleared. The whole-row rewrite serves
        test fixtures; production writers use the column-scoped methods below.
        """
        session_map = self._store.sessions
        with session_map._session_factory() as db:
            row = db.execute(
                select(SessionModel)
                .where(SessionModel.id == str(session.id))
                .where(SessionModel.tenant_id == session.tenant_id)
                .with_for_update()
            ).scalar_one_or_none()
            if row is None:
                insert_session(db, session_map, session)
                db.commit()
                return session
            if (
                row.status == "void"
                and session.status != "void"
            ):
                raise ValueError("session_void_status_terminal")
            if (
                expected_statuses is not None
                and row.status not in expected_statuses
            ):
                raise ValueError("session_status_changed_during_submit")
            if session.status != row.status:
                transition = transition_session_status(
                    db, session_id=str(session.id), tenant_id=session.tenant_id, from_statuses={row.status},
                    to_status=session.status, values={"updated_at": session.updated_at} if session.status == "void" else None,
                )
                if not transition.applied:
                    raise ValueError(f"session_status_transition_refused:{transition.status}")
            if session.status == "void":
                db.commit()
                return session
            payload = session.model_dump(mode="json")
            # Validate the frozen instrument once, under the status-transition lock.
            payload.update(frozen_instrument_values(session, row))
            # Internal provenance is written with the winning status CAS and
            # preserved when later callers rebuild from public serialization.
            payload["submit_source"] = row.submit_source or session.submit_source
            for attr_name, value in session_map._values_for_write(session.id, payload).items():
                setattr(row, attr_name, value)
            db.commit()
        return session

    def submit(
        self, session_id: UUID, *, tenant_id: str, effects: Callable[[Any], None] | None = None, **submit: Any,
    ) -> SessionTransition:
        """Candidate submit and the deadline freeze: one winner under the row lock (WS19 P-2).

        effects writes the rest of the submission in the same transaction when the transition applies.
        """
        with self._store.sessions._session_factory() as db:
            transition = submit_transition(db, session_id=str(session_id), tenant_id=tenant_id, **submit)
            if transition.applied and effects is not None:
                effects(db)
            db.commit()
        return transition

    def set_policy_value(self, session_id: UUID, *, tenant_id: str, key: str, value: Any) -> bool:
        with self._store.sessions._session_factory() as db:
            found = set_policy_value(db, session_id=str(session_id), tenant_id=tenant_id, key=key, value=value)
            db.commit()
        return found

    def record_notice_delivered(self, session_id: UUID, *, tenant_id: str, at: datetime) -> None:
        with self._store.sessions._session_factory() as db:
            record_notice_delivered(db, session_id=str(session_id), tenant_id=tenant_id, at=at)
            db.commit()

    def get_session(self, session_id: str | UUID) -> Session | None:
        return session_reads.get_session(self._store.sessions._session_factory, session_id)

    def get_sessions(self, session_ids: Iterable[UUID]) -> list[session_reads.SessionState]:
        return session_reads.get_sessions(self._store.sessions._session_factory, session_ids)

    def list_sessions(self, tenant_id: str, limit: int | None = None) -> list[Session]:
        return session_reads.list_sessions(self._store.sessions._session_factory, tenant_id, limit)

    def list_session_rows(self, tenant_id: str, limit: int | None = None) -> list[Session]:
        return session_reads.list_session_rows(self._store.sessions._session_factory, tenant_id, limit)

    def append_events(
        self,
        session_id: str | UUID,
        events: Iterable[EventItem | dict[str, Any]],
        *,
        producer: str,
        unique_event_types: frozenset[str] = frozenset(),
        guard: Callable[[list[dict[str, Any]]], None] | None = None,
        guard_event_types: tuple[str, ...] | None = None,
        session_guard: Callable[[Any, list[dict[str, Any]]], None] | None = None,
        on_insert: Callable[[Any], None] | None = None,
    ) -> int:
        stream_events = build_stream_events(events, producer=producer)
        return self._store.session_events.append_batch(
            session_id,
            stream_events,
            unique_event_types=unique_event_types,
            guard=guard,
            guard_event_types=guard_event_types,
            session_guard=session_guard,
            on_insert=on_insert,
        )

    def append_candidate_preflight_events(
        self,
        session_id: UUID,
        events: Iterable[EventItem | dict[str, Any]],
        *,
        defer_timebox_until_tour: bool = False,
    ) -> int:
        candidate_events = build_stream_events(events, producer="session_ingest")
        lifecycle_events = build_stream_events(
            [
                {
                    "event_type": "session_started",
                    "payload": {"source": "preflight_accepted"},
                    "producer_event_id": f"session-start:{session_id}",
                },
                *(
                    [
                        {
                            "event_type": "session_timebox_tour_deferred",
                            "payload": {},
                            "producer_event_id": f"session-timebox-tour-deferred:{session_id}",
                        }
                    ]
                    if defer_timebox_until_tour
                    else []
                ),
            ],
            producer="session_lifecycle",
        )
        return self._store.session_events.append_batch(
            session_id,
            [*candidate_events, *lifecycle_events],
            unique_event_types=frozenset(
                {"session_started", "session_timebox_tour_deferred"}
            ),
        )

    def list_events(self, session_id: UUID) -> list[dict[str, Any]]:
        return self._store.session_events.get(session_id, [])

    def count_events(self, session_id: UUID) -> int:
        return self._store.session_events.count(session_id)

    def assistant_turn_stop_state(
        self, session_id: UUID, *, turn_id: str, request_message_id: str,
    ) -> str | None:
        return self._store.session_events.assistant_turn_stop_state(
            session_id, turn_id=turn_id, request_message_id=request_message_id,
        )


def _served_score(payload: dict[str, Any] | None) -> ScoreResult | None:
    if payload is None:
        return None
    refuse_retired_protocol(stored_scoring_protocol(payload))
    return ScoreResult.model_validate(payload)


class SQLAlchemyScoringRepository(ScoreMaterializationRepository):
    def __init__(self, store: SQLStore) -> None:
        self._store = store

    def save_score(self, score: ScoreResult) -> ScoreResult:
        refuse_retired_protocol(score.scoring_protocol)
        assert_evaluator_conformance(score)
        # WS10 A3: every result belongs to a run (score_run_id is NOT NULL and
        # the serving read requires a completed current run). Reject a runless
        # save explicitly (rule 6) rather than deferring to a DB NOT NULL error.
        if score.score_run_id is None:
            raise ValueError("save_score requires score_run_id (WS10 A3: no runless result)")
        # Append-only across runs — key the row by the result's own id so
        # re-scoring inserts a new row instead of overwriting the session's.
        self._store.scores[score.id] = score.model_dump(mode="json")
        return score

    def finalize_score_attempt(
        self,
        *,
        tenant_id: str,
        session_id: UUID,
        run_id: str,
        score_result: ScoreResult,
        report: Report,
        scorer_version: str,
        model_id_served: str | None,
        projection_version: str | None = None,
        stream_position: int | None = None,
        employer_session_view_payload: dict[str, Any] | None = None,
        review_item: ReviewQueueItem | None = None,
        fence: Callable[[Any], None] | None = None,
    ) -> ScoreResult:
        """Persist result + report + run promotion as one transaction (WS10 A3).

        Applies the same conformance gates as ``save_score`` / ``save_report``, then hands the
        validated rows to the store's single-transaction, session-locked finalizer.
        """
        refuse_retired_protocol(score_result.scoring_protocol)
        assert_evaluator_conformance(score_result)
        sanitized_report = report.model_copy(update={"score_result": score_result})
        assert_report_evaluator_conformance(sanitized_report)
        result_payload = score_result.model_dump(mode="json")
        result_values = self._store.scores._values_for_write(result_payload["id"], result_payload)
        validated_employer_payload: dict[str, Any] | None = None
        if employer_session_view_payload is not None:
            if str(employer_session_view_payload.get("session_id")) != str(session_id):
                raise ValueError("employer session view session_id != finalize session")
            if str(employer_session_view_payload.get("tenant_id")) != tenant_id:
                raise ValueError("employer session view tenant_id != finalize tenant")
            validated_employer_payload = EmployerSessionView.model_validate(
                employer_session_view_payload
            ).model_dump(mode="json")
        self._store.finalize_score_attempt(
            tenant_id=tenant_id,
            session_id=session_id,
            run_id=run_id,
            result_values=result_values,
            report_payload=sanitized_report.model_dump(mode="json"),
            scorer_version=scorer_version,
            model_id_served=model_id_served,
            projection_version=projection_version,
            stream_position=stream_position,
            employer_session_view_payload=validated_employer_payload,
            fence=fence,
            review_queue_payload=(
                review_item.model_dump(mode="json") if review_item is not None else None
            ),
        )
        return score_result

    def get_score(self, session_id: UUID) -> ScoreResult | None:
        return _served_score(self._store.current_score_result(session_id))

    def get_score_for_run(self, session_id: UUID, score_run_id: UUID | str, *, db=None) -> ScoreResult | None:
        return _served_score(self._store.score_result_for_run(session_id, score_run_id, db=db))

    def save_report(self, report: Report) -> Report:
        refuse_retired_protocol(report.score_result.scoring_protocol)
        assert_report_evaluator_conformance(report)
        self._store.reports[report.session_id] = report.model_dump(mode="json")
        return report

    def get_report(self, session_id: UUID) -> Report | None:
        # WS10 A3 finding 4: serve the report tied to the completed current
        # result — never the raw report row, which could be stale/corrupt even
        # when get_score raises. ``None`` only when the session is genuinely
        # unscored (no result and no report).
        payload = self._store.current_serving_report(session_id)
        if payload is None:
            return None
        refuse_retired_protocol(stored_scoring_protocol(payload["score_result"]))
        return Report.model_validate(payload)

    def get_reports(self, session_ids: Iterable[UUID] | Select, *, tenant_id: str) -> dict[UUID, ServingReportSummary]:
        return {
            UUID(key): ServingReportSummary.model_validate(payload)
            for key, payload in self._store.current_serving_reports(session_ids, tenant_id=tenant_id).items()
        }

    def save_review_item(self, item: ReviewQueueItem) -> ReviewQueueItem:
        self._store.review_queue[item.session_id] = item.model_dump(mode="json")
        return item

    def get_review_item(self, session_id: UUID) -> ReviewQueueItem | None:
        payload = self._store.review_queue.get(session_id)
        if payload is None:
            return None
        return ReviewQueueItem.model_validate(payload)

    def save_export_run(self, run_id: UUID, session_id: UUID) -> dict[str, str]:
        payload = {"session_id": str(session_id)}
        self._store.exports[run_id] = payload
        return payload

    def get_export_run(self, run_id: UUID) -> dict[str, str] | None:
        payload = self._store.exports.get(run_id)
        if payload is None:
            return None
        return {"session_id": str(payload["session_id"])}


class SQLAlchemyBusinessContextRepository:
    def __init__(self, store: SQLStore) -> None:
        self._store = store

    def save_pack(self, pack: BusinessContextPack) -> BusinessContextPack:
        self._store.business_context_packs[pack.id] = pack.model_dump(mode="json")
        return pack

    def get_pack(self, pack_id: UUID) -> BusinessContextPack | None:
        payload = self._store.business_context_packs.get(pack_id)
        if payload is None:
            return None
        return BusinessContextPack.model_validate(payload)

    def list_packs(self, tenant_id: str) -> list[BusinessContextPack]:
        return [
            BusinessContextPack.model_validate(payload)
            for payload in self._store.business_context_packs.values_where(tenant_id=tenant_id)
            if payload["tenant_id"] == tenant_id
        ]


class SQLAlchemySourcePackRepository:
    def __init__(self, store: SQLStore) -> None:
        self._store = store

    def save_pack(self, pack: SourcePack) -> SourcePack:
        self._store.source_packs[pack.id] = pack.model_dump(mode="json")
        return pack

    def get_pack(self, pack_id: UUID) -> SourcePack | None:
        payload = self._store.source_packs.get(pack_id)
        if payload is None:
            return None
        return SourcePack.model_validate(payload)

    def list_packs(self, tenant_id: str) -> list[SourcePack]:
        return [
            SourcePack.model_validate(payload)
            for payload in self._store.source_packs.values_where(tenant_id=tenant_id)
            if payload["tenant_id"] == tenant_id
        ]


class SQLAlchemyGovernanceRepository:
    def __init__(self, store: SQLStore) -> None:
        self._store = store

    def append_audit_log(self, payload: dict[str, Any]) -> None:
        self._store.audit_logs.append(payload)
