"""The minted case title is the pack name verbatim.

Owner rule: candidate surfaces never say "sample". The Candidate Workspace
left-pane h1 renders the case title as data, so the generator must not
append marketing/internal suffixes to the authored pack name (live hit
2026-08-25: family v3 rendered "... core task sample" from a de-sampled
manifest because the pipeline re-added the suffix at mint time).
"""

from uuid import uuid4

from app.schemas.intake import BusinessContextPack
from app.services.generator_intake import build_intake_case


def _pack() -> BusinessContextPack:
    return BusinessContextPack(
        tenant_id="tenant_a",
        name="Plan an evidence-grounded recovery working day",
        role_focus="operations_coordination",
        role_context={"business_unit": "Operations", "tools": ["sql_workspace"]},
        job_description="Coordinate operational recovery planning.",
        core_task_description="Reconcile sources into a working-day plan.",
        constraints={"primary_block_id": "analysis_core"},
        materials_hints=[
            {"name": "request.md", "hint": "Stakeholder request thread"},
        ],
    )


def test_intake_case_title_is_the_pack_name_verbatim() -> None:
    case = build_intake_case(_pack(), source_pack_id=uuid4())

    assert case.title == "Plan an evidence-grounded recovery working day"
    assert "sample" not in case.title.lower()
