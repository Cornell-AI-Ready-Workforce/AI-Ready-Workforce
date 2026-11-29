"""Shared output_html_v1 and source_html_v1 bodies for the format wiring tests."""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.content.candidate_workspace_identity import workspace_content_hash
from app.core.output_html import canonicalize_output
from app.core.output_html_operations import apply_ops
from app.core.source_html import normalize_quote

API_ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = API_ROOT / "app/resources/output_templates"
SOURCE = (API_ROOT / "fixtures/source_html_v1/q3-regional-dashboard.html").read_text()


def template(profile: str) -> str:
    return (TEMPLATES / f"{profile}.html").read_text()


def canonical_template(profile: str) -> str:
    """The stored form of a template: pack validation canonicalizes output materials."""
    return canonicalize_output(template(profile)).decode("utf-8")


def filled(profile: str, texts: dict[str, str]) -> str:
    """The canonical template with these text elements set."""
    ops = [{"kind": "set_text", "id": element_id, "expected_text": "", "html": text} for element_id, text in texts.items()]
    return apply_ops(template(profile), ops).decode("utf-8")


DOCUMENT = filled("document", {"title": "Recovery plan", "p1": "Revenue grew <strong>4%</strong>."})
EMAIL = filled("email", {"from": "Dana", "to": "Lee", "subject": "Q3 West", "p1": "Numbers attached."})
DECK = filled("deck", {"s1-title": "Q3 review", "s3-title": "By region", "s3-r1c1": "West", "s3-r1c2": "$1.2M"})


OUTPUT_PROFILES = {"plan": "document", "update": "email", "brief": "deck"}


def output_session(profiles: dict[str, str] = OUTPUT_PROFILES, *, seed: bool = True,
                   contents: dict[str, str] | None = None) -> str:
    """A legacy-persona session whose output slots map to `outputs/<slot>.html` pack drafts
    (the canonical profile template unless `contents` names a body). Without `seed`, no slot path has a file."""
    from helpers import create_candidate_workspace_family
    from app.repositories.runtime import session_repository
    from app.schemas.sessions import Session
    from app.services.instrument_snapshot import build_instrument_snapshot
    from app.services.source_pack_workspace import frozen_instrument_workspace_seed_plan, seed_generated_source_pack_workspace

    family = create_candidate_workspace_family()
    snapshot = build_instrument_snapshot(family, tenant_id="tenant_a")
    pack = snapshot["pack"]
    pack["materials"] = [material for material in pack["materials"] if not material["metadata"].get("deliverable")] + [
        {"id": key, "reference": {"source_pack_id": pack["id"], "material_id": key}, "title": f"outputs/{key}.html",
         "content": (contents or {}).get(key) or canonical_template(profile), "metadata": {
             "candidate_visible": True, "path": f"outputs/{key}.html", "artifact_type": "html", "ai_draft": True,
             "content_mode": "output_html_v1", "deliverable": key, "deliverable_label": key.title()}}
        for key, profile in profiles.items()]
    session = Session(tenant_id="tenant_a", task_family_id=family.id, candidate_id="candidate_1", status="active",
                      instrument_snapshot=snapshot, simulation_spec_id=str(snapshot["simulation_spec"]["id"]),
                      simulation_spec_version=str(snapshot["simulation_spec"]["version"]),
                      policy={"raw_content_opt_in": True, "assistant_mode": "assessment_ai_assisted",
                              "workspace_runtime": "candidate_workspace"})
    session_repository.save_session(session)
    if seed:
        seed_generated_source_pack_workspace(str(session.id), frozen_instrument_workspace_seed_plan(
            snapshot, tenant_id="tenant_a"))
    return str(session.id)


def stamped_source_metadata(content: str = SOURCE, **extra) -> dict:
    """Source material metadata with the pack build stamp of this content."""
    return {"content_mode": "source_html_v1", "artifact_type": "html",
            "source_checked_sha256": workspace_content_hash(content), **extra}


def quote_segment(quote: str) -> dict:
    return {"quote": quote, "quote_sha256": hashlib.sha256(normalize_quote(quote).encode("utf-8")).hexdigest()}
