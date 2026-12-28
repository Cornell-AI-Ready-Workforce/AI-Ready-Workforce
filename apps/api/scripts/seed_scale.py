"""Migrate and bulk-seed an empty, disposable aiw_scale_* database (#406)."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import secrets
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import scale_workload as workload

from scripts.scale_local import reject_libpq_overrides
from scripts.scale_seed_clone import clone_history, snapshot_templates


def validate_target(database_url: str) -> None:
    from sqlalchemy.engine import make_url
    reject_libpq_overrides()
    url = make_url(database_url)
    if (url.get_backend_name() != "postgresql" or not (url.database or "").startswith("aiw_scale_")
            or url.host not in {"localhost", "127.0.0.1", "::1"}
            or (url.port or 5432) in {5432, 5433, 55433} or url.query):
        raise ValueError("Scale gate requires a disposable aiw_scale_* PostgreSQL database on an isolated loopback port")


def write_private(path: Path, content: str) -> None:
    path.touch(mode=0o600, exist_ok=False)
    path.write_text(content)


def seed_prior_result(db, *, tenant_id, session_id):
    """Retain the live report and add a resolvable prior version to the disposable template."""
    from uuid import uuid4
    from sqlalchemy import select
    from app.models.entities import ReportModel, ScoreResultModel, ScoreRunModel
    from app.models.score_promotions import ScorePromotionModel
    from app.services.score_switch import _saved

    runs, scores = ScoreRunModel.__table__, ScoreResultModel.__table__
    current = db.execute(select(runs).where(
        runs.c.tenant_id == tenant_id, runs.c.session_id == session_id, runs.c.is_current.is_(True),
    )).mappings().one()
    result = db.execute(select(scores).where(
        scores.c.tenant_id == tenant_id, scores.c.session_id == session_id, scores.c.score_run_id == current["id"],
    )).mappings().one()
    prior_id, result_id = str(uuid4()), str(uuid4())
    db.execute(runs.insert(), {**current, "id": prior_id, "is_current": False, "job_id": None,
                               "job_attempt": None, "judge_checkpoint_provenance": None})
    db.execute(scores.insert(), {**result, "id": result_id, "score_run_id": prior_id})
    saved = _saved(db.scalars(select(ReportModel).where(
        ReportModel.tenant_id == tenant_id, ReportModel.session_id == session_id,
    )).one())
    saved["score_result_id"] = result_id
    saved["payload"]["score_result"].update(id=result_id, score_run_id=prior_id)
    db.add(ScorePromotionModel(tenant_id=tenant_id, session_id=session_id, prior_run_id=prior_id,
                               promoted_run_id=current["id"], saved_report=saved))


def seed_optional_history(row: dict) -> None:
    """Populate optional growing relations, so empty-table plans cannot hide regressions."""
    from uuid import uuid4
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.workspace import (
        CandidateWorkspaceArtifactRevisionModel,
        CandidateWorkspaceChangeSetModel,
        CandidateWorkspaceContextItemModel,
        CandidateWorkspaceMessageModel,
        CandidateWorkspaceToolInvocationModel,
        CandidateWorkspaceStagedOutputModel,
    )
    from app.models.sessions import (
        DeliverableModel,
        OralResponseModel,
    )
    from app.models.entities import (
        HumanReviewModel,
        AssistantFeedbackModel,
        SubmissionReviewModel,
        EvidencePacketModel,
    )
    common = {"tenant_id": row["tenant_id"], "session_id": row["session_id"]}
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        seed_prior_result(db, **common)
        revision = db.scalar(select(CandidateWorkspaceArtifactRevisionModel).where(
            CandidateWorkspaceArtifactRevisionModel.artifact_id == row["artifact_id"]
        ).order_by(CandidateWorkspaceArtifactRevisionModel.revision_number.desc()).limit(1))
        message = db.scalar(select(CandidateWorkspaceMessageModel).where(
            CandidateWorkspaceMessageModel.session_id == row["session_id"]
        ).order_by(CandidateWorkspaceMessageModel.seq).limit(1))
        db.add(CandidateWorkspaceContextItemModel(
            **common, context_item_id=str(uuid4()), created_by_subject=row["candidate_id"],
            source_kind="artifact_revision", source_id=row["artifact_id"], source_revision_id=revision.revision_id,
            source_content_hash=revision.content_hash, segments=[], removed_at=now,
        ))
        db.add(CandidateWorkspaceChangeSetModel(
            **common, changeset_id=str(uuid4()), status="rejected", summary="scale", rationale="scale",
            operations=[], decided_at=now,
        ))
        db.add(CandidateWorkspaceToolInvocationModel(
            **common, invocation_id=str(uuid4()), assistant_turn_id=str(uuid4()), request_message_id=message.message_id,
            step_index=0, provider_tool_call_id="scale", tool_name="read", arguments={"artifact_id": row["artifact_id"]},
            status="failed", error_code="artifact_not_found", completed_at=now,
        ))
        db.add(DeliverableModel(**common, id=str(uuid4()), content_markdown=json.dumps(revision.content),
                                embedded_artifacts=[], status="submitted"))
        db.add(OralResponseModel(**common, id=str(uuid4()), clip_type="reflection", mime_type="audio/webm",
                                 status="transcribed", transcript_text="scale", transcription_model="smoke"))
        db.add(HumanReviewModel(**common, review_status="pending"))
        db.add(CandidateWorkspaceStagedOutputModel(
            **common, staged_output_id=str(uuid4()), output_type="document", content=revision.content,
            status="discarded", created_by_actor="assistant"))
        db.add(AssistantFeedbackModel(**common, id=str(uuid4()), candidate_id=row["candidate_id"],
                                      helpful=True, confusion_tags=[]))
        db.add(SubmissionReviewModel(**common, id=str(uuid4()), reviewer_id="scale-owner",
                                     dimension_scores=[], composite_score=0))
        db.add(EvidencePacketModel(**common, packet_id=str(uuid4()), schema_version="1.0",
                                  continuity_ids={}, packet={}))
        db.commit()


def seed_retry_checkpoints(conn):
    """Exercise checkpoint indexes with inactive, future retries, never with a published job."""
    from sqlalchemy import text
    from aiw_scoring.engine_api import checkpoint_digest
    from app.services.steps_checkpoint_store import VERSION

    # Scale-only records test cardinality and linkage. Real checkpoint content is checked
    # during the synthetic lifecycle, before successful publication clears it.
    sample = {"source": "scale_history"}
    conn.execute(text("""WITH interrupted AS (
        INSERT INTO score_runs
            (id, tenant_id, session_id, scorer_version, rubric_record_id, rubric_version, rubric_owner_tenant_id,
             status, is_current, created_at, job_id, job_attempt, mode)
        SELECT gen_random_uuid()::text, j.tenant_id, j.target_id, r.scorer_version, r.rubric_record_id,
               r.rubric_version, r.rubric_owner_tenant_id, 'failed', false, j.created_at, j.id, j.attempt_count, 'live'
        FROM job_runs j JOIN assessment_participants p ON p.tenant_id=j.tenant_id AND p.session_id=j.target_id
        JOIN score_runs r ON r.tenant_id=p.tenant_id AND r.session_id=p.source_session_id AND r.is_current
        WHERE j.tenant_id='scale-0' AND j.job_type='score' AND j.status='retrying' AND j.next_attempt_at > now()
        RETURNING id, tenant_id, session_id, job_id, job_attempt, created_at
    )
    INSERT INTO steps_judge_checkpoints
        (tenant_id, session_id, job_id, dimension, source_score_run_id, source_job_attempt, payload_version,
         binding_sha256, binding_manifest, payload_sha256, payload, created_at)
    SELECT tenant_id, session_id, job_id, 'description', id, job_attempt, :version,
           :digest, CAST(:sample AS json), :digest, CAST(:sample AS json), created_at
    FROM interrupted"""), dict(version=VERSION, digest=checkpoint_digest(sample), sample=json.dumps(sample)))


def seed_feedback(client, row):
    condition = workload.debrief(client, row)["feedback_condition"]
    if condition == "ai_feedback_chat":
        workload.feedback_chat(client, row)
        workload.score(row)
    elif condition != "ai_feedback":
        raise RuntimeError("Unexpected scale feedback condition")


def seed_history_task_two(client, row, engine, *, mode):
    """Only the plan gate needs synthetic failed jobs and retry checkpoints."""
    from sqlalchemy import text
    from app.services.jobs import process_jobs_until_empty

    launched = workload.next_task(client, row)
    if mode == "load" and row["tenant_id"] == "scale-1":
        # This tenant has one pair. Leave its clock visible to the sweep, with no deadline to expire.
        headers = workload.candidate_headers(launched["candidate_id"], launched["tenant_id"])
        clock = workload.request(client, "POST", f"/v1/sessions/{launched['session_id']}/timebox/pause", headers=headers)
        if clock["timebox_state"] != "paused":
            raise RuntimeError("scale_history_pause_failed")
        return
    task_two = workload.prepare(client, launched)
    workload.submit(client, task_two)
    if mode == "load":
        workload.score(task_two)
        return
    # COPY accepts only terminal jobs. Park the score before draining segment annotation.
    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE job_runs SET status='failed_permanent', attempt_count=max_attempts, completed_at=now()
            WHERE tenant_id=:tenant AND target_id=:session AND job_type='score' AND status='pending'
            RETURNING id
        """), dict(tenant=row["tenant_id"], session=task_two["session_id"])).scalar_one()
    process_jobs_until_empty(worker_id="scale-worker")


def summarize_seed(engine, tables, *, mode):
    """Set the history mix and measure the maintained seed database."""
    from sqlalchemy import func, select, text

    totals, relation_bytes = Counter(), {}
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        if mode == "plans":
            # Preserve scored Task 1 evidence. Schedule alternate Task 2 retries beyond the rehearsal.
            conn.execute(text("""WITH ranked AS (
                SELECT score_job_id, row_number() OVER (ORDER BY session_id) AS n
                FROM assessment_participants WHERE tenant_id='scale-0' AND attempt_index=2)
                UPDATE job_runs SET status='retrying', attempt_count=max_attempts-1,
                    completed_at=NULL, next_attempt_at=now() + interval '365 days'
                FROM ranked WHERE job_runs.id=ranked.score_job_id AND ranked.n % 2 = 1"""))
            seed_retry_checkpoints(conn)
        # Trigger updates leave live summary rows on tail pages; plain VACUUM cannot compact them.
        conn.execute(text("VACUUM (FULL, ANALYZE) job_dispatch_summary"))
        conn.execute(text("VACUUM (ANALYZE)"))
        for table in tables:
            count = conn.execute(select(func.count()).select_from(table)).scalar_one()
            totals[table.name] = count
            relation_bytes[table.name] = conn.execute(text("SELECT pg_total_relation_size(:name)"),
                                                     {"name": table.name}).scalar_one()
        feedback_instances = conn.execute(text(
            "SELECT count(*) FROM event_logs WHERE event_type='feedback_instance_served'"
        )).scalar_one()
        states = dict(conn.execute(text("SELECT status, count(*) FROM sessions GROUP BY status")).all())
        job_states = dict(conn.execute(text("SELECT status, count(*) FROM job_runs GROUP BY status")).all())
    return totals, relation_bytes, feedback_instances, states, job_states


def seed(owner_url: str, *, sessions: int, tenants: int, random_seed: int, output: Path,
         participants: int = 200, family_manifest: Path | None = None, mode: str = "load"):
    from sqlalchemy import create_engine, text
    from alembic import command
    from alembic.config import Config

    validate_target(owner_url)
    if not 1 <= tenants <= sessions or participants < 1:
        raise ValueError("Require sessions >= tenants >= 1 and participants >= 1")
    engine = create_engine(owner_url)
    with engine.connect() as conn:
        if conn.execute(text("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")).scalar():
            raise ValueError("Scale seeding requires an empty database; never overwrites data")
    if family_manifest is None or not family_manifest.is_file():
        raise ValueError("Pass --family-manifest with the production sync_family input")
    if tenants != 2 or sessions < 4 or sessions % 2:
        raise ValueError("Require two tenants and an even session count >= 4")
    started = time.monotonic()
    workload.configure(owner_url, container=False)
    os.environ["AIW_SKIP_STARTUP_PROBE"] = "true"
    api = Path(__file__).resolve().parents[1]
    cfg = Config(str(api / "alembic.ini"))
    cfg.set_main_option("script_location", str(api / "alembic"))
    cfg.set_main_option("sqlalchemy.url", owner_url)
    cfg.attributes["database_url_override"] = owner_url
    command.upgrade(cfg, "head")

    from fastapi.testclient import TestClient
    from app.main import app
    from app.db.base import Base
    from scripts.provision_runtime_role import provision_runtime_role

    workload.install_provider()

    rng = random.Random(random_seed)
    tables = list(Base.metadata.sorted_tables)
    manifest, ratios = [], {}
    sessions_by_tenant = {}
    with TestClient(app) as client:
        for tenant_index in range(tenants):
            condition = "ai_feedback" if mode == "load" and tenant_index == 1 else "ai_feedback_chat"
            catalog = workload.create_catalog(client, f"scale-{tenant_index}", family_manifest,
                                              feedback_condition=condition)
            row = workload.prepare(client, workload.launch(client, workload.create_participant(client, catalog)))
            # Four exchanges and six saves model a short working session. Sizes use
            # the public synthetic sample's authored materials, not participant data.
            source_files = sorted((api.parents[1] / "examples/assessments/mint-manifests/generator-smoke").rglob("*.md"))
            sizes = [len(p.read_bytes()) for p in source_files if p.name != "README.md"]
            if not sizes:
                raise RuntimeError("Synthetic sample content is missing")
            sizes = [max(sizes), *(p.stat().st_size for p in (api / "app/resources/output_templates").glob("*.html"))]
            for index in range(6):
                size = rng.choice(sizes)
                content = " ".join(rng.choices(["evidence", "draft", "source", "check"], k=size // 5 + 1))[:size]
                workload.save(client, row, content=content + str(index))
                if index < 4:
                    workload.turn(client, row)
            workload.submit(client, row)
            workload.score(row)
            workload.self_assessment(client, row)
            seed_feedback(client, row)
            seed_history_task_two(client, row, engine, mode=mode)
            seed_optional_history(row)
            tenant = catalog["tenant_id"]
            templates, catalog_ids = snapshot_templates(engine, tables, tenant)
            # Only identifiers are prepared. Study-entry creates the burst's participants.
            if tenant_index == 0:
                manifest = [{**workload.arrival(tenant), "run_id": catalog["run_id"]} for _ in range(participants)]
            ratios[tenant] = {name: len(rows) for name, rows in templates.items()}
            # All growing history shares one audit queue. Keep one pair for cross-tenant checks.
            count = (sessions - 2) // 2 if tenant_index == 0 else 1
            sessions_by_tenant[tenant] = count * len(templates["sessions"])
            clone_history(engine, tables, templates, catalog_ids, tenant=tenant, count=count, rng=rng)
            print(f"seeded tenant {tenant_index + 1}/{tenants}: {count * 2} sessions", flush=True)
    totals, relation_bytes, feedback_instances, states, job_states = summarize_seed(engine, tables, mode=mode)
    password = secrets.token_hex(32)
    provision_runtime_role(owner_url=owner_url, role_name="aiw_scale_runtime", password=password)
    engine.dispose()
    output.mkdir(parents=True, exist_ok=True)
    write_private(output / "runtime-password", password)
    write_private(output / "participants.json", json.dumps(manifest, indent=2) + "\n")
    report = {"mode": mode, "sessions": sessions, "sessions_by_tenant": sessions_by_tenant,
              "tenants": tenants, "random_seed": random_seed,
              "elapsed_seconds": time.monotonic() - started, "per_lifecycle": ratios, "sessions_per_lifecycle": 2,
              "rows": dict(totals),
              "relation_bytes": relation_bytes, "session_states": states, "job_states": job_states,
              "family_manifest": family_manifest.name, "history_age_days": [30, 90],
              "artifact_content_size_sources_bytes": sizes, "feedback_instances": feedback_instances,
              "launch_participants": participants}
    (output / "seed.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner-url", default=os.environ.get("AIW_SCALE_OWNER_URL"), required="AIW_SCALE_OWNER_URL" not in os.environ)
    parser.add_argument("--mode", choices=("load", "plans"), default="load")
    parser.add_argument("--sessions", type=int, default=20_000)
    parser.add_argument("--tenants", type=int, default=2)
    parser.add_argument("--random-seed", type=int, default=406)
    parser.add_argument("--participants", type=int, default=200)
    parser.add_argument("--family-manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("output/db-scale"))
    args = parser.parse_args()
    seed(args.owner_url, sessions=args.sessions, tenants=args.tenants, random_seed=args.random_seed,
         output=args.output, participants=args.participants, family_manifest=args.family_manifest, mode=args.mode)


if __name__ == "__main__":
    main()
