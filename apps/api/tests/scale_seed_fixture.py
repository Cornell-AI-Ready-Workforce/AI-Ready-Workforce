"""A public synthetic two-attempt, HTML-output v3 pack for the scale seeder."""

from aiw_scoring.engine_api import compile_unit

from html_format_helpers import DOCUMENT, EMAIL
from scenario_bundle_fixtures import two_attempt_bundle
from scripts.build_recovery_day_unit import recovery_day_unit
from scripts.seed_qa_session import SYNTHETIC_QA_BODY


def synthetic_bundle():
    bundle = two_attempt_bundle()
    unit = recovery_day_unit("recovery_day_v3")
    resolved = compile_unit(unit["files"], unit["rubric"], unit["binding"])
    flow = bundle["manifest"]["flow_config"]
    flow.update(scoring_binding=dict(id=resolved.binding_id, binding_sha256=resolved.binding_sha256,
                                    facts_sha256=resolved.facts_sha256),
                deliverable_roles={"plan": "primary", "reply": "email"},
                deliverable_labels={"plan": "plan", "reply": "reply email"}, primary_source_label="request email")
    bundle["scoring"] = unit
    for task in (1, 2):
        originals = bundle["materials"][f"attempt_{task}"]
        for original in originals:
            if original["metadata"].get("deliverable"):
                original["metadata"].update(deliverable=None, ai_draft=False)
        sources = [dict(id=f"source_{index}", title=row["title"], file=f"inputs/source_{index}.txt",
                        content=SYNTHETIC_QA_BODY, metadata=dict(candidate_visible=True, artifact_type="text",
                                                             path=row["title"], deliverable=None))
                   for index, row in enumerate(resolved.facts[task]["sources"])]
        outputs = [dict(id=slot, title=f"outputs/{slot}.html", file=f"outputs/{slot}.html", content=content,
                        metadata=dict(candidate_visible=True, artifact_type="html", content_mode="output_html_v1",
                                      path=f"outputs/{slot}.html", deliverable=slot,
                                      deliverable_label=flow["deliverable_labels"][slot], ai_draft=True))
                   for slot, content in (("plan", DOCUMENT), ("reply", EMAIL))]
        bundle["materials"][f"attempt_{task}"] = sorted([*originals, *sources, *outputs], key=lambda row: row["file"])
    return bundle


def synthetic_manifest(root):
    from scripts.aiw_ops_lib.scenario_bundles import _render
    for relative, content in _render(synthetic_bundle()).items():
        path = root / str(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return root / "manifest.yaml"
