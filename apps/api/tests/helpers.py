

# Deterministic generation without a provider, for tests that only need a reviewed family.
FIXTURE_GENERATE = {"mode": "fixture", "template_id": "tpl_assessment_survey_signal_v1"}


def bootstrap_published_session(client, admin_headers, *, idem="bootstrap-gen"):
    """Create → generate → review → publish a task family and open a session.

    Returns {"session_id", "case_id", "task_family_id"} of real, persisted rows
    so tests can target genuine entities (e.g. red-team probes need a session
    that actually exists).
    """
    from app.services.jobs import process_jobs_until_empty
    from bound_family import publish_bound

    case_res = create_validated_case(
        client,
        headers=admin_headers,
        json={
            "title": "Scenario",
            "scenario": "Analyze KPI changes and document uncertainty.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "dashboard_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": [
                "sql_workspace",
                "dashboard_workspace",
                "copilot",
            ],
        },
    )
    case_id = case_res.json()["id"]
    gen_res = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": idem},
        json=FIXTURE_GENERATE,
    )
    process_jobs_until_empty()
    tf_id = client.get(
        f"/v1/jobs/{gen_res.json()['job_id']}/result", headers=admin_headers
    ).json()["result"]["task_family"]["id"]
    client.post(
        f"/v1/task-families/{tf_id}/review",
        headers=admin_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    publish_bound(
        client, tf_id,
        headers=admin_headers,
        json=valid_publish_payload(),
    )
    session_res = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": tf_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False},
        },
    )
    return {
        "session_id": session_res.json()["id"],
        "case_id": case_id,
        "task_family_id": tf_id,
    }


def create_validated_case(client, path="/v1/cases", *, headers, json):
    """Create a grounded, explicitly declared case and validate it."""
    payload = dict(json)
    if payload.get("source_pack_id") is None:
        source_pack = client.post(
            "/v1/source-packs",
            headers=headers,
            json={
                "title": f"{payload.get('title', 'Test case')} source grounding",
                "description": "Synthetic test-only grounding for live generation.",
                "source_type": "program_material",
                "materials": [
                    {
                        "id": "test_source",
                        "title": "test-source.md",
                        "content": "Synthetic evidence prepared for this test case.",
                        "metadata": {"candidate_visible": True},
                    }
                ],
                "permissions": {
                    "allowed_for_generation": True,
                    "synthetic_only": True,
                    "source_pack_owner": "test_fixture",
                    "source_pack_version": "1",
                },
                "retention_ttl_days": 30,
                "reviewer_note_visibility": "staff_only",
            },
        )
        assert source_pack.status_code == 201, source_pack.text
        source_pack_id = source_pack.json()["id"]
        approved = client.post(
            f"/v1/source-packs/{source_pack_id}/approve",
            headers=headers,
            json={"review_note": "Approved synthetic test grounding."},
        )
        assert approved.status_code == 200, approved.text
        payload["source_pack_id"] = source_pack_id

    created = client.post(path, headers=headers, json=payload)
    assert created.status_code == 201, created.text
    validated = client.post(
        f"/v1/cases/{created.json()['id']}/validate",
        headers=headers,
    )
    assert validated.status_code == 200, validated.text
    return created


def ensure_task_family(task_family_id, *, tenant_id="tenant_a"):
    """Seed the case_spec -> task_family FK parents for a directly-referenced
    ``task_family_id`` (SQLite now enforces FKs — WS10 A3 finding P2). No-op when
    the task family already exists. Returns the task_family_id as a str.
    """
    from datetime import datetime, timezone
    from uuid import uuid4

    from app.db.session import SessionLocal
    from app.models.instruments import CaseSpecModel, TaskFamilyModel

    tf_id = str(task_family_id)
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        if db.get(TaskFamilyModel, tf_id) is not None:
            return tf_id
        case_id = str(uuid4())
        # Flush the case before the task family: these models declare table-level
        # FKs but no ORM relationships, so the unit of work can't infer insert
        # order, and FK enforcement checks immediately.
        db.add(
            CaseSpecModel(
                id=case_id,
                tenant_id=tenant_id,
                title="seed",
                scenario="seed",
                artifacts=[],
                metrics=[],
                allowed_tools=[],
                simulator_block_ids=[],
                simulator_tool_ids=[],
                status="draft",
                version="v1",
                datasets=[],
                parts=[],
                blueprint_summary={},
                blueprint_validation={},
                created_at=now,
                updated_at=now,
            )
        )
        db.flush()
        db.add(
            TaskFamilyModel(
                id=tf_id,
                tenant_id=tenant_id,
                case_id=case_id,
                variants=[],
                # A real UUID: task-family resolution validates TaskFamily.rubric_id
                # as a UUID, so a sentinel string breaks any path that reads it back.
                rubric_id=str(uuid4()),
                status="published",
                version=1,
                generation_diagnostics={},
                scoring_config={},
            )
        )
        db.commit()
    return tf_id


def create_candidate_workspace_family(*, tenant_id="tenant_a"):
    # The bodies are in workspace_family.py, so helpers.py stays under 20,000 bytes. The imports run
    # in the functions because tests_tenancy_postgres imports this module as tests.helpers.
    from workspace_family import create_candidate_workspace_family as create

    return create(tenant_id=tenant_id)


def create_two_attempt_candidate_workspace_family(*, tenant_id="tenant_a"):
    from workspace_family import create_two_attempt_candidate_workspace_family as create

    return create(tenant_id=tenant_id)


def create_frozen_session(
    *,
    tenant_id="tenant_a",
    candidate_id="candidate_1",
    task_prompt="Complete the assessment task.",
    policy=None,
    status="active",
    final_response=None,
    assessment_template_id=None,
    allowed_tools=None,
    rubric_key="quality",
    rubric_keys=None,
    unit=True,
):
    """Create a real authoring chain plus the required frozen instrument.

    The session is frozen before the family has a scoring unit, so it scores on the package path, like a session
    that predates the unit rule. The family then gains the unit of its materials, so it can launch new sessions;
    unit=False keeps the family without one.
    """
    from app.schemas.cases import (
        CaseSpec,
        Rubric,
        RubricDimension,
        TaskVariant,
    )
    from app.schemas.sessions import (
        Session,
    )
    from app.schemas.score_protocols import ScoringBinding
    from app.schemas.task_families import (
        TaskFamily,
        TaskFamilyFlowConfig,
    )
    from bound_family import STUDY1_BINDING
    from app.services.instrument_snapshot import build_instrument_snapshot
    from app.repositories.runtime import case_repository, session_repository
    from app.services.source_packs import persist_single_attempt_instrument_pack

    case = CaseSpec(
        tenant_id=tenant_id,
        title="Test assessment",
        scenario="Complete the test assessment.",
        artifacts=[],
        metrics=[],
        allowed_tools=allowed_tools or [],
        simulator_block_ids=["analysis_core"],
        simulator_tool_ids=allowed_tools or ["copilot"],
        status="published",
        version="v1",
    )
    rubric = Rubric(
        dimensions=[
            RubricDimension(
                key=key,
                anchor="Produces a useful deliverable.",
                weight=1.0,
                score_bands={"1": "weak", "3": "adequate", "5": "strong"},
            )
            for key in (rubric_keys or [rubric_key])
        ],
        version="v1",
    )
    variant = TaskVariant(prompt=task_prompt)
    # A retired protocol cannot launch (L541), so the family is on the live steps_v1 protocol.
    family = TaskFamily(
        case_id=case.id,
        variants=[variant],
        rubric_id=rubric.id,
        status="published",
        version=1,
        flow_config=TaskFamilyFlowConfig(scoring_protocol="steps_v1", scoring_binding=ScoringBinding(**STUDY1_BINDING)),
    )
    family, _ = persist_single_attempt_instrument_pack(
        task_family=family,
        tenant_id=tenant_id,
        title=case.title,
        approved_by="system:test_fixture",
    )
    case_repository.save_case(case)
    case_repository.save_rubric(rubric, owner_tenant_id=tenant_id)
    case_repository.save_task_family(family)
    instrument_snapshot = build_instrument_snapshot(
        family,
        tenant_id=tenant_id,
        assessment_template_id=assessment_template_id,
        session_policy=policy or {},
    )
    session = Session(
        tenant_id=tenant_id,
        task_family_id=family.id,
        candidate_id=candidate_id,
        status=status,
        final_response=final_response,
        policy=policy or {},
        instrument_snapshot=instrument_snapshot,
        simulation_spec_id=str(instrument_snapshot["simulation_spec"]["id"]),
        simulation_spec_version=str(
            instrument_snapshot["simulation_spec"]["version"]
        ),
    )
    session_repository.save_session(session)
    from family_unit import attach_unit

    if unit:
        attach_unit(family.id, roles=False)
    return session


def enqueue_live_score_job_for_test(
    session_id,
    *,
    tenant_id="tenant_a",
    user_id="test_live_scorer",
):
    """Enqueue the live worker path without reopening the production HTTP route."""
    from uuid import UUID

    from app.core.security import UserContext
    from app.repositories.runtime import session_repository
    from submission_fixtures import ensure_live_score_job_for_session

    session = session_repository.get_session(UUID(str(session_id)))
    if session is None or session.tenant_id != tenant_id:
        raise AssertionError("test live-score session is unavailable")
    return ensure_live_score_job_for_session(
        session=session,
        user=UserContext(
            role="hiring_specialist",
            user_id=user_id,
            organization_id=tenant_id,
            org_slug=tenant_id,
        ),
    )


def append_test_scoring_events(session_id, events, *, producer):
    """Append synthetic scoring evidence through an explicit trusted producer.

    Tests use this seam instead of impersonating a candidate at the HTTP event
    ingress. Production simulations must exercise the real domain/runtime
    endpoint that owns the evidence.
    """
    from app.events.envelope import TrustClass
    from app.events.registry import resolve_producer
    from app.repositories.runtime import session_repository

    resolved = resolve_producer(producer)
    if resolved.trust_class is not TrustClass.SERVER_AUTHORITATIVE:
        raise AssertionError("test scoring evidence requires a trusted producer")
    return session_repository.append_events(
        session_id,
        events,
        producer=producer,
    )


def append_test_client_observations(
    session_id,
    events,
):
    """Append retired browser observations for legacy/retention fixtures.

    These rows remain explicitly client-observed and are therefore excluded
    from the scoring projection. New production browser capture must use the
    typed interaction contract introduced by its owning workstream.
    """
    from app.schemas.sessions import EventItem
    from app.services.raw_content_retention import (
        sanitize_event_payload_for_raw_content_policy,
    )
    from app.repositories.runtime import session_repository

    sanitized = [
        sanitize_event_payload_for_raw_content_policy(
            EventItem.model_validate(event),
        )
        for event in events
    ]
    return session_repository.append_events(
        session_id,
        sanitized,
        producer="session_ingest",
    )


def ensure_session(session_id, *, tenant_id="tenant_a", status="submitted", task_family_id=None, candidate_id="cand"):
    """Seed session FK parents and frozen case columns; return its string ID."""
    from datetime import datetime, timezone
    from uuid import uuid4

    from app.db.session import SessionLocal
    from app.models.sessions import SessionModel
    from session_instrument_fixtures import session_instrument_columns

    sid = str(session_id)
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        if db.get(SessionModel, sid) is not None:
            return sid
    tf_id = ensure_task_family(
        task_family_id if task_family_id is not None else uuid4(), tenant_id=tenant_id
    )
    with SessionLocal() as db:
        db.add(
            SessionModel(
                id=sid,
                tenant_id=tenant_id,
                **session_instrument_columns(tenant_id),
                task_family_id=tf_id,
                candidate_id=candidate_id,
                status=status,
                policy={},
                config_snapshot={},
                created_at=now,
                updated_at=now,
            )
        )
        db.commit()
    return sid


def ensure_job_run(job_id, *, tenant_id="tenant_a", attempt_count, session_id=None):
    """Seed a ``job_runs`` row for a score job a test finalizes directly.

    ``finalize_score_attempt`` fails closed on a missing owning job (WS10 A3
    finding R3-1): a run that names ``job_id`` is promoted only while a
    ``job_runs`` row exists at the run's ``job_attempt``. Tests that fabricate a
    run with ``job_id`` set (rather than going through the real job pipeline,
    which always creates the row) must seed the job. No-op when it exists.
    """
    from datetime import datetime, timezone

    from app.db.session import SessionLocal
    from app.models.jobs import JobRunModel

    jid = str(job_id)
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        if db.get(JobRunModel, jid) is not None:
            return jid
        db.add(
            JobRunModel(
                id=jid,
                tenant_id=tenant_id,
                created_by="worker",
                job_type="score",
                target_type="session",
                target_id=str(session_id) if session_id is not None else "session",
                status="running",
                request_payload={},
                attempt_count=attempt_count,
                max_attempts=3,
                created_at=now,
                updated_at=now,
            )
        )
        db.commit()
    return jid


STEPS_LEVELS = {"description": 3, "delegation": 4, "discernment": 2, "diligence": 5}


def steps_score(session_id, *, levels=None, scored_at=None):
    """A synthetic steps_v1 result: the four levels set its dimension scores and overall score (0.7 by default)."""
    from app.schemas.contracts import ScoreResult
    from app.schemas.score_protocols import STEPS_CONFIDENCE, STEPS_NEEDS_HUMAN_REVIEW, StepsSessionRecord, steps_scores

    sha, levels = "a" * 64, levels or STEPS_LEVELS
    dimension = {"lower_bound": False, "yes": 4, "medium_or_hard": 2, "hard": 1, "item_statuses": {"des_1": "yes"},
                 "faults": {"des_9": False}, "cannot_assess": []}
    record = StepsSessionRecord.model_validate({
        "version_label": "recovery_day_v1", "order_rule": "hash", "dimension_order": sorted(levels), "packet_sha256": sha,
        "entry_sha256": sha, "dimensions": {name: {**dimension, "level": level} for name, level in levels.items()},
        "pins": {**{key: sha for key in ("rubric_sha256", "prompt_sha256", "levels_table_sha256", "binding_sha256",
                                         "tier_source_sha256", "facts_sha256")},
                 "engine_sha": "3e601a4d0", "model_route": "nto.gemini-4-argon", "reasoning_effort": "high"},
    })
    dimension_scores, overall_score = steps_scores(record)
    return ScoreResult(
        session_id=session_id, scoring_protocol="steps_v1", session_record=record, objective_metrics={},
        dimension_scores=dimension_scores, overall_score=overall_score, confidence=STEPS_CONFIDENCE,
        needs_human_review=STEPS_NEEDS_HUMAN_REVIEW, scorer_version="3e601a4d0", rubric_version="recovery_day_v1",
        model_id="nto.gemini-4-argon", llm_traces=[], **({"scored_at": scored_at} if scored_at else {}),
    )


def persist_scored_result(session_id, score, *, report=None, tenant_id="tenant_a"):
    """Persist a servable score as the current attempt (WS10 A3).

    Every ``score_results`` row belongs to a run and the serving read requires a
    completed+current run, so direct-save tests must go through a run: record a
    running run, link + save the result, optionally save its report, then
    complete the run. The test fixture supplies explicit synthetic evidence
    before crossing the production repository boundary.
    """
    from uuid import UUID

    from app.repositories.runtime import scoring_repository
    from app.services.score_run import (
        RubricProvenance,
        complete_score_run,
        record_score_run,
    )

    # The run + result carry composite FKs to the session; seed the chain if the
    # caller passed a fabricated session_id (WS10 A3 finding P2).
    ensure_session(session_id, tenant_id=tenant_id, status="scored")

    run = record_score_run(
        tenant_id=tenant_id,
        session_id=str(session_id),
        scorer_version=score.scorer_version,
        rubric=RubricProvenance(
            rubric_record_id="test-rubric",
            version=score.rubric_version,
            owner_tenant_id=None,
        ),
        status="running",
        is_current=False,
    )
    linked = score.model_copy(update={"score_run_id": UUID(run["id"])})
    saved = scoring_repository.save_score(linked)
    if report is not None:
        scoring_repository.save_report(report.model_copy(update={"score_result": saved}))
    complete_score_run(
        tenant_id=tenant_id,
        session_id=str(session_id),
        run_id=run["id"],
        status="completed",
    )
    return saved


def valid_publish_payload(**overrides):
    payload = {
        "approver_note": "validity and governance gates approved",
        "validity_review": {
            "approved": True,
            "job_task_grounding": "The workflow is tied to daily analyst prioritization and written recommendations.",
            "competency_map": ["analysis", "communication", "AI verification"],
            "role_level": "Entry-level analyst role with bounded data and writing expectations.",
            "hr_reviewability": "HR can inspect the rubric, evidence links, and review triggers.",
            "accommodation_policy": "Alternative formats and additional time can be configured before launch.",
            "ai_use_policy": "AI assistance is allowed only under the configured session mode and must be evident in logs.",
            "scoring_boundaries": "Scores measure rubric dimensions, not protected traits or final employment decisions.",
            "reviewer": "hr_reviewer_1",
            "approval_rationale": "The assessment is job-related, reviewable, and policy-bounded.",
        },
        "governance_policy": {
            "ai_mode": "allowed",
            "duration_minutes": 45,
            "modality": "data",
            "human_review_threshold": 0.7,
            "candidate_feedback_visibility": "summary",
            "integrity_ai_accommodation_policy": (
                "Integrity signals and accommodation handling route to human review."
            ),
            "retention_audit_policy": "Derived telemetry retained for 90 days; raw content requires explicit opt-in.",
        },
    }
    payload.update(overrides)
    return payload


def submit_self_assessment(client, session_id, headers):
    response = client.post(
        f"/v1/assessment-sessions/{session_id}/self-assessment",
        headers=headers, json={"rating": 3, "comment": None},
    )
    assert response.status_code == 201, response.text
    return response.json()
