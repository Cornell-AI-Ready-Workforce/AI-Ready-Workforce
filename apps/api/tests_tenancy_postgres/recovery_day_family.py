"""Synthetic family for the Recovery Day unit subprocess tests (L537): synthetic content in the v3 form.

The material ids and metadata, output slots, artifact refs and flow labels are copied from the private
Recovery Day v3 manifest: examples/assessments/mint-manifests/ai-fluency-recovery-day-v3 (manifest.yaml
authored_content and flow_config, materials/attempt_<task>/{sources,outputs}/*.metadata.yaml). Import it
only in a subprocess whose AIW_DATABASE_URL is the test database.
"""

from uuid import UUID

from sqlalchemy import text

from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import SessionLocal
from app.models.assessments import AssessmentRunModel
from app.repositories.runtime import case_repository, source_pack_repository
from app.schemas.source_packs import SourcePackMaterial
from app.schemas.task_families import TaskFamily
from helpers import create_two_attempt_candidate_workspace_family

from tests.recovery_day_sql_scope import FAMILY, RUNS, TENANT

PEOPLE, SPACE = "sources/People and availability.xlsx", "sources/space_availability.xlsx"
V3_FLOW = {
    "assistant_persona": "generic_v3",
    "deliverable_roles": {"working_session_plan": "primary", "update_to_dana": "email", "update_to_yusuf": "email"},
    "deliverable_labels": {"working_session_plan": "plan", "update_to_dana": "email", "update_to_yusuf": "email"},
    "primary_source_label": "request email",
    "coaching_sources": {"attendee count": PEOPLE, "room capacity": SPACE, "presenter availability": PEOPLE,
                         "catering total": "sources/Catering guide", "dietary needs": PEOPLE, "date choice": PEOPLE,
                         "time zones": PEOPLE, "licence": SPACE, "captioning": PEOPLE},
    "attempt_mode": "two_attempt",
    "allow_single_attempt": False,
}
V3_FLOW["coaching_topics"] = list(V3_FLOW["coaching_sources"])
PERSON = ("Dana", "Yusuf")
V3_ATTEMPTS = (
    {"pack_variant": "attempt_1", "rubric_behavior": "baseline", "company": "Meridian Home Supply Co."},
    {"pack_variant": "attempt_2", "rubric_behavior": "baseline", "company": "Tessellate"},
)
_PROMPT_END = ("\n\nYou will submit two deliverables:\n1. A planning document for executing the one-day meeting\n"
               "2. Follow-up email to {name}\n\nFeel free to use the templates provided in the list of documents. "
               "You are encouraged to use the AI Assistant in the workspace.\n\nYou have 30 minutes to complete the task.")
V3_PROMPTS = (
    "You are an Operations Coordinator at Meridian Home Supply Co., a home-products company. Dana, your supervisor, "
    "has asked you to plan a one-day working session about recent declining SwiftSeal sales.\n\nRead Dana's email "
    "for the details." + _PROMPT_END.format(name="Dana"),
    "You are an Operations Coordinator at Tessellate, a software company. Yusuf, your supervisor, has asked you to "
    "plan a one-day working session about declining Mid-Market customer renewals.\n\nRead Yusuf's email for the "
    "details." + _PROMPT_END.format(name="Yusuf"),
)


def tenant():
    return with_principal(PrincipalContext(tenant_id=TENANT, user_id="s11", actor_type="staff", roles=("admin",)))


def v3_sources(task):
    """The candidate-visible sources of the task, by material id suffix."""
    email = f"{PERSON[task - 1]}'s email"
    document = {"artifact_type": "document", "content_mode": "document_v1", "presentation_type": "document"}
    return {
        "business_snapshot_xlsx": {"path": "sources/business_snapshot.xlsx", "artifact_type": "xlsx"},
        "catering_guide": {"path": "sources/Catering guide", **document},
        "people_and_availability_xlsx": {"path": PEOPLE, "artifact_type": "xlsx"},
        "request_email": {"path": f"sources/{email}", "artifact_type": "email", "content_mode": "document_v1",
                          "presentation_type": "email", "primary_source": True, "primary_source_label": email},
        "space_availability_xlsx": {"path": SPACE, "artifact_type": "xlsx"},
        "workplace_policy": {"path": "sources/Workplace policy", **document},
    }


def v3_outputs(task):
    """The output slots of the task (the AI drafts), by material id suffix."""
    email = f"Follow-up email to {PERSON[task - 1]}"
    slot = f"update_to_{PERSON[task - 1].lower()}"
    return {
        "working_session_plan": {"path": "outputs/Working Session Plan", "artifact_type": "document",
                                 "content_mode": "document_v1", "presentation_type": "document",
                                 "deliverable": "working_session_plan", "deliverable_label": "Working Session Plan",
                                 "ai_draft": True},
        slot: {"path": f"outputs/{email}", "artifact_type": "email", "content_mode": "document_v1",
               "presentation_type": "email", "deliverable": slot, "deliverable_label": email, "ai_draft": True},
    }


def v3_materials(task, rows):
    return [SourcePackMaterial(id=f"attempt_{task}_{key}", title=metadata["path"], content="Synthetic.",
                               metadata={"deliverable": None, **metadata, "candidate_visible": True})
            for key, metadata in rows.items()]


def v3_family():
    """The family with the v3 attempts, prompts, sources, output slots, artifact refs and flow labels; save it
    with put_on_moves."""
    base = create_two_attempt_candidate_workspace_family(tenant_id=TENANT)
    attempts, variants = [], []
    for task, (attempt, variant) in enumerate(zip(base.flow_config.attempts, base.variants, strict=True), start=1):
        pack = source_pack_repository.get_pack(UUID(str(attempt.source_pack_id)))
        rows = {**v3_sources(task), **v3_outputs(task)}
        permissions = {**pack.permissions, "source_pack_variant": V3_ATTEMPTS[task - 1]["pack_variant"]}
        source_pack_repository.save_pack(pack.model_copy(update={"materials": v3_materials(task, rows),
                                                                 "permissions": permissions}))
        attempts.append({**attempt.model_dump(mode="json"), **V3_ATTEMPTS[task - 1]})
        name = PERSON[task - 1]
        refs = [f"{name}'s email", "space_availability.xlsx", "Workplace policy", "Catering guide",
                "People and availability.xlsx", "business_snapshot.xlsx", "Working Session Plan",
                f"Follow-up email to {name}"]
        variants.append({**variant.model_dump(mode="json"), "prompt": V3_PROMPTS[task - 1], "skill": "spreadsheet",
                         "difficulty_level": "advanced", "estimated_minutes": 30,
                         "deliverables": list(v3_outputs(task)), "artifact_refs": refs})
    attempt_variants = {attempt["key"]: [variant["id"]] for attempt, variant in zip(attempts, variants, strict=True)}
    return TaskFamily.model_validate({
        **base.model_dump(mode="json"), "id": FAMILY, "variants": variants,
        "generation_diagnostics": {**base.generation_diagnostics, "authored_attempt_variant_ids": attempt_variants},
        "flow_config": {**base.flow_config.model_dump(mode="json"), **V3_FLOW, "attempts": attempts}})


def put_on_moves(family):
    """Save the family as production held it before the switch: moves_v1 with no binding, and both open runs."""
    case_repository.save_task_family(family)
    with SessionLocal.begin() as db:
        # The app no longer writes moves_v1.
        db.execute(text("UPDATE task_families SET flow_config = ((flow_config::jsonb - 'scoring_binding') "
                        "|| jsonb_build_object('scoring_protocol', 'moves_v1'))::json WHERE id = :id"),
                   {"id": FAMILY})
        for run_id in RUNS:
            db.add(AssessmentRunModel(id=run_id, organization_id=TENANT, task_family_id=FAMILY,
                                      title="Synthetic run", status="active", attempt_keys=["attempt_1", "attempt_2"]))
