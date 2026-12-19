"""Derive a two-attempt copy of the public generator-smoke assessment for E2E.

The control arm's Task 1 reflection exists only in a two-attempt run, and no
public manifest has two attempts. This applies the derivation that
apps/api/tests/test_authored_manifest_generation.py already validates: the
authored variants split across two attempts, and Task 2's materials are Task
1's with the case ids renamed, so the two source packs differ. The copy's
scoring unit binds Task 2 to Task 1's facts sheet with the same rename. The
package is written under the ignored apps/app/.e2e/fixtures directory with
fixed bytes, so a later seed replays the first import of the copy. Prints the
manifest path relative to the repository root.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil

import yaml
from aiw_scoring.binding_resolution import compute_facts_sha256
from aiw_scoring.engine_facts import effective_sha256, facts_file_bytes

REPO_ROOT = Path(__file__).resolve().parents[4]
SOURCE = REPO_ROOT / "examples/assessments/mint-manifests/generator-smoke"
TARGET = REPO_ROOT / "apps/app/.e2e/fixtures/generator-smoke-two-attempt"
RENAME = ("CS-10", "CS-20")
# The library refuses a version label it already holds with other unit bytes, and the QA bootstrap seeds
# generator-smoke first.
VERSION_LABEL = "generator_smoke_two_attempt_v2"


def _json_bytes(data: dict) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()


def bind_task_2(target: Path, manifest: dict) -> None:
    """Add a Task 2 facts sheet (Task 1's with the case ids renamed) and its overlay fields (Task 1's) to the
    copy's unit, give the unit its own version label, then repin the binding and the manifest."""
    scoring = target / "scoring"
    unit = {**yaml.safe_load((scoring / "unit.yaml").read_text()), "version_label": VERSION_LABEL}
    (scoring / "unit.yaml").write_text(yaml.safe_dump(unit, sort_keys=False))
    binding_path = scoring / unit["binding"]
    binding = json.loads(binding_path.read_text())
    overlay_path = scoring / binding["overlay"]["file"]
    overlay = json.loads(overlay_path.read_text())
    overlay["2"] = overlay["1"]
    overlay_raw = _json_bytes(overlay)
    overlay_path.write_bytes(overlay_raw)
    binding["overlay"]["sha256"] = hashlib.sha256(overlay_raw).hexdigest()
    (row,) = binding["facts"]
    task_1 = (scoring / row["approved"]["file"]).read_bytes()
    sheet = {**json.loads(task_1.decode().replace(*RENAME)), "task": 2}
    task_2 = facts_file_bytes(sheet)
    name = row["approved"]["file"].replace("task1", "task2")
    (scoring / name).write_bytes(task_2)
    binding["facts"].append({
        "task": 2,
        "approved": {**row["approved"], "file": name, "sha256": hashlib.sha256(task_2).hexdigest()},
        "effective_sha256": effective_sha256(sheet),
    })
    raw = _json_bytes(binding)
    binding_path.write_bytes(raw)
    manifest["flow_config"]["scoring_binding"].update(
        binding_sha256=hashlib.sha256(raw).hexdigest(), facts_sha256=compute_facts_sha256({1: task_1, 2: task_2})
    )


def derive(target: Path = TARGET) -> Path:
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(SOURCE, target)
    manifest_path = target / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text())
    # Tells the copy apart from generator-smoke in the scenario library.
    manifest["name"] = f"{manifest['name']} (two attempts)"
    variants = manifest["authored_content"]["attempts"]["attempt_1"]["variants"]
    manifest["authored_content"]["attempts"] = {
        "attempt_1": {"variants": [variants[0]]},
        "attempt_2": {"variants": [variants[1]]},
    }
    manifest["variant_intent"]["variant_count"] = 1
    manifest["flow_config"]["attempt_mode"] = "two_attempt"
    manifest["flow_config"]["attempts"].append(
        {**manifest["flow_config"]["attempts"][0], "key": "attempt_2", "pack_variant": "near_transfer"}
    )
    shutil.copytree(target / "materials/attempt_1", target / "materials/attempt_2")
    for material in (target / "materials/attempt_2").rglob("*"):
        if material.is_file() and not material.name.endswith(".metadata.yaml"):
            material.write_text(material.read_text().replace(*RENAME))
    bind_task_2(target, manifest)
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False))
    return manifest_path


if __name__ == "__main__":
    print(derive().relative_to(REPO_ROOT))
