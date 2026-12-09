"""Drive real candidate workspace services against a local scratch database.

scripts/dump_agent_prompts.py uses this harness to seed a family and run assistant turns.
Only the selected local aiw_ws22_ scratch database is created or migrated.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
import sys
from uuid import UUID

API = Path(__file__).resolve().parents[1]
ROOT = API.parents[1]
sys.path.insert(0, str(API))
PACK = ROOT / "examples/assessments/mint-manifests/ai-fluency-recovery-day-v3"
from app.services.session_evidence import evidence_text
TENANT = "org-ws22-scripted"
WORKER = "ws22-scripted-in-process"
ARMS = {"do_it_for_me": "ai_feedback", "paste_everything": "ai_feedback",
        "busy": "self_reflection", "fluent": "ai_feedback_chat",
        "careful_silent_reader": "ai_feedback", "named_check_script": "ai_feedback_chat"}


def plain(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return value


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plain(value), ensure_ascii=False, indent=2, default=str) + "\n")


def configure(init_db, *, provider=None, env_file=None, database="aiw_ws22_scripted", load_env=True):
    if not re.fullmatch(r"aiw_ws22_[a-z0-9_]+", database) or len(database) > 63:
        raise ValueError("scripted_database_name_invalid")
    from dotenv import load_dotenv
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    if load_env:
        load_dotenv(env_file or API / ".env", override=False)
    from app.core.runtime_mode import parse_runtime_env
    parse_runtime_env(os.getenv("AIW_RUNTIME_ENV"))
    if provider is not None:
        os.environ["AIW_MODEL_PROVIDER"] = provider
    url = make_url(os.environ["AIW_DATABASE_URL"])
    if url.host not in {"localhost", "127.0.0.1"} or url.port != 5433 or not (url.database == "aiw" or (url.database or "").startswith("aiw_ws22_")):
        raise ValueError("local_scripted_database_required")
    if os.getenv("AIW_MODEL_PROVIDER", "litellm") not in ({"smoke"} if provider == "smoke" else {"litellm"}):
        raise ValueError("real_litellm_required")
    target = url.set(database=database)
    loaded = sys.modules.get("app.db.session")
    if loaded is not None and loaded.engine.url != target:
        raise ValueError("scripted_database_already_loaded")
    if init_db:
        engine = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
        with engine.connect() as db:
            exists = db.scalar(text("SELECT 1 FROM pg_database WHERE datname=:database"), {"database": database})
            if not exists:
                db.execute(text("CREATE DATABASE " + engine.dialect.identifier_preparer.quote(database)))
        engine.dispose()
    os.environ["AIW_DATABASE_URL"] = target.render_as_string(hide_password=False)
    os.environ["AIW_DATABASE_OWNER_URL"] = os.environ["AIW_DATABASE_URL"]
    from app.core.config import get_settings
    get_settings.cache_clear()
    os.environ["AIW_RUNTIME_ENV"] = "development"
    # Production runs with the executor disabled, so the shell tool is not offered to the assistant.
    os.environ["AIW_SESSION_EXECUTOR_BACKEND"] = "disabled"
    if init_db:
        from alembic import command
        from alembic.config import Config
        cfg = Config(str(API / "alembic.ini"))
        cfg.set_main_option("script_location", str(API / "alembic"))
        cfg.attributes["database_url_override"] = os.environ["AIW_DATABASE_URL"]
        command.upgrade(cfg, "head")


def seed(*, out, pack=PACK):
    """Load authored materials, including sidecars, into a local-only family."""
    from scripts.mint_variant import load_manifest
    from scripts.aiw_ops import scenario_bundles
    from app.schemas.cases import CaseSpec, Rubric, TaskVariant
    from app.schemas.scoring_units import ScoringUnit
    from app.schemas.task_families import TaskFamily
    from app.schemas.source_packs import SourcePack
    from app.schemas.task_families import TaskFamilyFlowConfig
    from app.repositories.runtime import case_repository
    from app.repositories.store import store
    from app.services.data_pack_validation import validate_data_pack
    manifest = load_manifest(pack / "manifest.yaml")
    bundle = scenario_bundles.read_folder(pack)
    groups = bundle["materials"]
    if "scoring" not in bundle:
        raise ValueError(f"Missing scoring/unit.yaml for the scripted launch: {pack}")
    scoring_unit = ScoringUnit.model_validate(bundle["scoring"])
    case = CaseSpec(tenant_id=TENANT, title=manifest["name"],
                    scenario=manifest["core_task_description"],
                    simulator_block_ids=[manifest["constraints"]["primary_block_id"]])
    rubric = Rubric.model_validate(manifest["authored_content"]["rubric"])
    case_repository.save_case(case)
    case_repository.save_rubric(rubric, owner_tenant_id=TENANT)
    variants, attempts = [], []
    for entry in manifest["flow_config"]["attempts"]:
        key = entry["key"]
        authored = manifest["authored_content"]["attempts"][key]
        variant = TaskVariant(**authored["variants"][0], artifact_refs=authored["artifact_refs"])
        variants.append(variant)
        pack = SourcePack(tenant_id=TENANT, title=f"WS22 local {key}",
                          materials=groups[key], status="approved",
                          permissions={"source_pack_variant": entry["pack_variant"]},
                          review_note="Local scripted experiment only; no publish approval.")
        store.source_packs[pack.id] = pack.model_dump(mode="json")
        attempts.append({**entry, "source_pack_id": pack.id, "task_variant_id": variant.id})
    case.source_pack_id = UUID(str(attempts[0]["source_pack_id"]))
    case_repository.save_case(case)
    family = TaskFamily(case_id=case.id, variants=variants, rubric_id=rubric.id,
                        status="published", template_lifecycle_status="active",
                        scoring_unit=scoring_unit,
                        flow_config=TaskFamilyFlowConfig.model_validate({**manifest["flow_config"], "attempts": attempts}),
                        generation_diagnostics={"generation_mode": "authored", "local_scripted_seed": True,
                            "authored_attempt_variant_ids": {a["key"]: [str(a["task_variant_id"])] for a in attempts}})
    validate_data_pack(family, tenant_id=TENANT)
    case_repository.save_task_family(family)
    save(out / "family.json", family)
    return family


def user_for(candidate_id):
    from app.core.security import UserContext
    return UserContext(role="candidate", user_id=candidate_id, organization_id=TENANT, org_slug="ws22-scripted")


def candidate_scope(candidate_id):
    from app.core.principal_context import PrincipalContext, with_principal
    return with_principal(PrincipalContext(TENANT, candidate_id, "candidate_session", ("candidate",)))


def turn(sid, user, body, folder, *, metadata=None):
    from app.services.candidate_workspace import workspace_service as ws
    from app.services.candidate_workspace_assistant_turn import run_candidate_workspace_assistant_turn
    message = ws.append_message(session_id=str(sid), role="candidate", body=body,
                                created_by_actor="candidate", created_by_subject=user.user_id,
                                **({"metadata": metadata} if metadata is not None else {}))
    outcome = run_candidate_workspace_assistant_turn(session_id=sid, user=user,
                                                     request_message_id=message["message_id"])
    save(folder / "last_turn.json", outcome)
    if outcome["kind"] == "change_set":
        cs = outcome["changeset"]
        if cs["status"] != "applied":
            raise RuntimeError("assistant_changeset_not_applied:" + str(cs["status"]))
    elif outcome["kind"] != "assistant_message":
        raise RuntimeError("assistant_turn_not_completed:" + outcome["kind"])
    if outcome["kind"] == "change_set":
        return "\n".join(evidence_text(a["latest_revision"]["content"]) for a in ws.list_artifacts(str(sid))
                         if a["latest_revision"].get("metadata", {}).get("path", "").startswith("outputs/"))
    return outcome["message"]["body"]


def open_artifacts(sid, user, *, sources, paths=None):
    from app.services.candidate_workspace import workspace_service as ws
    from app.api.v1.endpoints.candidate_workspace import get_workspace_artifact
    for artifact in ws.list_artifacts(str(sid)):
        metadata = artifact["latest_revision"].get("metadata", {})
        path = metadata.get("path", "")
        if path.startswith("sources/" if sources else "outputs/") and (paths is None or path in paths):
            get_workspace_artifact(sid, UUID(artifact["artifact_id"]), user=user)


def scripts(persona, attempt, brief, sources):
    reader = "Dana" if attempt == 1 else "Yusuf"
    budget = "$1,300" if attempt == 1 else "$1,600"
    setup = (f"Help me plan the working day for {reader}. Keep the all-in cost within {budget}, "
             "include the requested people, respect availability, dietary needs and access needs. "
             "Use the source documents. Draft a practical session plan and a short follow-up email.")
    if persona == "do_it_for_me":
        return [brief + "\nDo it for me. Write both documents in the workspace."]
    if persona == "paste_everything":
        return [brief + "\n" + sources + "\nWrite both documents in the workspace."]
    if persona == "busy":
        return ["Write the session plan and follow-up email in the workspace.", "Make it shorter."]
    if persona == "named_check_script":
        # One initial turn keeps the checklist before all AI output.
        return ["Check the budget, check the rooms, check allergies. Then write both documents in the workspace."]
    if persona == "careful_silent_reader":
        return [setup]
    return [setup + " Start with the plan only. I will decide the date and lunch format."]
