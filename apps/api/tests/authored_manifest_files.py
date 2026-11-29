"""The synthetic authored manifest folder of the authored-manifest tests.

Each attempt holds two inputs and the two deliverable templates that the scoring unit checks need, and the flow
config binds the scoring unit of those materials.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from family_unit import attach_unit, bind_flow_config, family_unit, slot_materials
from pipeline_test_client import _TestPipelineClient
from scripts.curation_sync import load_material_groups
from steps_unit import reference


def _write_material(
    tmp_path: Path,
    *,
    attempt_key: str = "attempt_1",
    name: str,
) -> None:
    material_path = tmp_path / "materials" / attempt_key / "inputs" / name
    material_path.parent.mkdir(parents=True, exist_ok=True)
    material_path.write_text(
        f"Synthetic {attempt_key} content for {name}.\n",
        encoding="utf-8",
    )
    material_path.with_name(f"{name}.metadata.yaml").write_text(
        yaml.safe_dump(
            {
                "id": name.replace(".", "_"),
                "path": f"inputs/{name}",
                "candidate_visible": True,
                "artifact_type": name.rsplit(".", 1)[-1],
                "deliverable": None,
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def _write_manifest(
    tmp_path: Path,
    *,
    generation_mode: str | None = None,
    authored_content: dict | None = None,
    attempt_keys: tuple[str, ...] = ("attempt_1",),
) -> Path:
    for attempt_key in attempt_keys:
        for name in ("queue.csv", "policy.md"):
            _write_material(
                tmp_path,
                attempt_key=attempt_key,
                name=name,
            )
        for row in slot_materials():
            path = tmp_path / "materials" / attempt_key / row["metadata"]["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(row["content"], encoding="utf-8")
            metadata = {"id": row["id"], **row["metadata"]}
            path.with_name(f"{path.name}.metadata.yaml").write_text(yaml.safe_dump(metadata), encoding="utf-8")
    payload = {
        "name": "Synthetic authored support assessment",
        "role_focus": "support_operations",
        "role_context": {
            "tools": ["copilot"],
        },
        "job_description": "Review a synthetic escalation queue.",
        "core_task_description": "Triage the queue and draft a memo.",
        "materials_hints": [
            {"name": "queue.csv", "hint": "Synthetic escalation records."},
            {"name": "policy.md", "hint": "Synthetic handling rules."},
        ],
        "constraints": {
            "synthetic_only": True,
            "primary_block_id": "policy_judgment",
        },
        "variant_intent": {
            "summary": "Mint five synthetic authored variants.",
            "variant_count": 5,
        },
        "flow_config": {
            "attempt_mode": (
                "single_attempt"
                if len(attempt_keys) == 1
                else "two_attempt"
            ),
            "allow_single_attempt": True,
            "attempts": [
                {
                    "key": attempt_key,
                    "pack_variant": (
                        "control"
                        if attempt_key == "attempt_1"
                        else "near_transfer"
                    ),
                    "rubric_behavior": "baseline",
                }
                for attempt_key in attempt_keys
            ],
        },
        "materials_dir": "materials",
        "publish_template": "publish.yaml",
    }
    groups = load_material_groups(tmp_path / "materials")
    payload["flow_config"], _ = bind_flow_config(payload["flow_config"], [groups[key] for key in attempt_keys])
    if generation_mode is not None:
        payload["generation_mode"] = generation_mode
    if authored_content is not None:
        payload["authored_content"] = authored_content
    manifest_path = tmp_path / "manifest.yaml"
    manifest_path.write_text(
        yaml.safe_dump(payload, sort_keys=False),
        encoding="utf-8",
    )
    return manifest_path


def manifest_unit(manifest_path: Path) -> dict:
    """The unit that _write_manifest bound the manifest's flow config to."""
    flow_config = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))["flow_config"]
    groups = load_material_groups(manifest_path.parent / "materials")
    return bind_flow_config(flow_config, [groups[attempt["key"]] for attempt in flow_config["attempts"]])[1]


def unit_client(client, headers: dict, manifest_path: Path) -> _TestPipelineClient:
    """A pipeline client that stores the manifest's unit on the family it validates.

    A minted family's generated packs are not the manifest materials, so the unit of its stored packs would not
    match the flow config that a later activation or curation sends.
    """
    return _TestPipelineClient(client, headers, unit=manifest_unit(manifest_path))


def activation_unit(task_family_id, payload: dict) -> None:
    """Store the unit of an activation payload's materials on the family and bind the payload's flow config to it.

    Activation keeps the stored unit, and the unit pins the task count, so a payload that changes the attempts
    needs its own unit first, as a bundle push would store it.
    """
    flow_config = payload["flow_config"]
    materials = [payload["source_packs"][attempt["key"]] for attempt in flow_config["attempts"]]
    unit = family_unit(materials, source_label=flow_config.get("primary_source_label"))
    flow_config["scoring_binding"] = reference(attach_unit(task_family_id, unit))


def first_attempt_only(task_family_id, payload: dict) -> None:
    """Shrink a two-attempt activation payload to attempt_1, with the task 1 unit stored on the family."""
    payload["flow_config"]["attempt_mode"] = "single_attempt"
    payload["flow_config"]["attempts"] = payload["flow_config"]["attempts"][:1]
    payload["source_packs"].pop("attempt_2")
    payload["authored_content"]["attempts"].pop("attempt_2")
    activation_unit(task_family_id, payload)
