"""Write the Recovery Day scoring unit into a scenario bundle folder and print its unit_sha256 (L537).

The unit holds package bytes of the selected engine rubric, the study1 binding and both facts sheets.
The overlay and engine files stay package pins. recovery_day_v1 keeps version_pins(); recovery_day_v2
uses the L630 pins; the default recovery_day_v3 compiles the draft 15 package bytes. The folder form is
aiw_ops_lib/scoring_folder.py.

Usage: uv run python apps/api/scripts/build_recovery_day_unit.py BUNDLE_FOLDER
"""

import argparse
from importlib.resources import files
from pathlib import Path

import yaml
from aiw_scoring.engine_api import compile_unit, unit_pins, unit_sha256

from app.services.recovery_day_v3 import recovery_day_v3_unit
from app.services.steps_binding import RECOVERY_DAY_PINS
from scripts.library_engine_upgrade import repin_manifest

LABEL = "recovery_day_v3"
RUBRIC, BINDING = "scenario/study1-draft13.json", "scenario/study1-binding.json"
# Unit path -> package path. The binding bytes name the facts sheet paths, so those keep the package paths.
PACKAGE_PATHS = {
    BINDING: "schemas/rubrics/study1-binding.json",
    **{f"rating/facts-sheet-v1-task{task}.json": f"rating/facts-sheet-v1-task{task}.json" for task in (1, 2)},
}


def recovery_day_unit(version_label: str = LABEL) -> dict:
    """Check each generated unit against its registered pins before writing it."""
    if version_label not in RECOVERY_DAY_PINS:
        raise SystemExit("recovery_day_unit_label_invalid")
    if version_label == "recovery_day_v3":
        unit = recovery_day_v3_unit()
    else:
        rubric = RUBRIC if version_label == "recovery_day_v1" else "scenario/study1-draft13-l630.json"
        paths = {**PACKAGE_PATHS, rubric: rubric.replace("scenario/", "schemas/rubrics/")}
        package = files("aiw_scoring")
        # Newline translation would change the pinned bytes.
        unit_files = {path: package.joinpath(source).read_bytes().decode("utf-8") for path, source in paths.items()}
        unit = {"version_label": version_label, "rubric": rubric, "binding": BINDING, "files": unit_files}
    resolved = compile_unit(unit["files"], unit["rubric"], unit["binding"])
    if unit_pins(resolved) != RECOVERY_DAY_PINS[version_label]():
        raise SystemExit("recovery_day_unit_pins_mismatch")
    return unit


def write_unit(folder: Path, unit: dict) -> None:
    """scoring/unit.yaml holds the unit keys without files; scoring/PATH holds each file's text."""
    manifest = folder / "manifest.yaml"
    if not manifest.is_file():
        raise SystemExit(f"recovery_day_unit_bundle_folder_required: {folder}")
    scoring = folder / "scoring"
    if scoring.exists():
        raise SystemExit(f"recovery_day_unit_scoring_folder_exists: {scoring}")
    original = manifest.read_bytes()
    reference = yaml.safe_load(original).get("flow_config", {}).get("scoring_binding")
    updated = original
    if reference is not None:
        resolved = compile_unit(unit["files"], unit["rubric"], unit["binding"])
        if (reference.get("id") != resolved.binding_id or reference.get("facts_sha256") != resolved.facts_sha256
                or reference.get("binding_sha256") not in {pins()["binding_sha256"] for pins in RECOVERY_DAY_PINS.values()}):
            raise SystemExit("recovery_day_unit_binding_mismatch")
        updated = repin_manifest(original, resolved)
    for path, text in unit["files"].items():
        target = scoring / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
    keys = {key: value for key, value in unit.items() if key != "files"}
    (scoring / "unit.yaml").write_text(yaml.safe_dump(keys, sort_keys=False), encoding="utf-8")
    if updated != original:
        manifest.write_bytes(updated)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="the scenario bundle folder that gets scoring/")
    parser.add_argument("--version-label", choices=tuple(RECOVERY_DAY_PINS), default=LABEL)
    args = parser.parse_args(argv)
    folder = args.folder
    unit = recovery_day_unit(args.version_label)
    write_unit(folder, unit)
    print(unit_sha256(unit))


if __name__ == "__main__":
    main()
