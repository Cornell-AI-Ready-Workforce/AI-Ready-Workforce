"""Write the Recovery Day scoring unit into a scenario bundle folder and print its unit_sha256 (L537).

The unit holds package bytes of the selected engine rubric, the study1 binding and both facts sheets.
The overlay and engine files stay package pins. recovery_day_v1 keeps version_pins(); recovery_day_v2
uses the L630 pins; recovery_day_v3 compiles the draft 15 package bytes. The folder form is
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

LABEL = "recovery_day_v1"
RUBRIC, BINDING = "scenario/study1-draft13.json", "scenario/study1-binding.json"
# Unit path -> package path. The binding bytes name the facts sheet paths, so those keep the package paths.
PACKAGE_PATHS = {
    RUBRIC: "schemas/rubrics/study1-draft13.json",
    BINDING: "schemas/rubrics/study1-binding.json",
    **{f"rating/facts-sheet-v1-task{task}.json": f"rating/facts-sheet-v1-task{task}.json" for task in (1, 2)},
}


def recovery_day_unit(version_label: str = LABEL) -> dict:
    """Compile v3 from its package bytes; check v1/v2 against RECOVERY_DAY_PINS."""
    if version_label == "recovery_day_v3":
        unit = recovery_day_v3_unit()
        compile_unit(unit["files"], unit["rubric"], unit["binding"])
        return unit
    if version_label not in RECOVERY_DAY_PINS:
        raise SystemExit("recovery_day_unit_label_invalid")
    rubric = RUBRIC if version_label == LABEL else "scenario/study1-draft13-l630.json"
    paths = {rubric if path == RUBRIC else path:
             "schemas/rubrics/study1-draft13-l630.json" if path == RUBRIC and version_label != LABEL else source
             for path, source in PACKAGE_PATHS.items()}
    package = files("aiw_scoring")
    # read_bytes, not read_text: newline translation would change the pinned bytes.
    unit_files = {path: package.joinpath(source).read_bytes().decode("utf-8") for path, source in paths.items()}
    expected = RECOVERY_DAY_PINS[version_label]()
    if unit_pins(compile_unit(unit_files, rubric, BINDING)) != expected:
        raise SystemExit("recovery_day_unit_pins_mismatch")
    return {"version_label": version_label, "rubric": rubric, "binding": BINDING, "files": unit_files}


def write_unit(folder: Path, unit: dict) -> None:
    """scoring/unit.yaml holds the unit keys without files; scoring/PATH holds each file's text."""
    if not (folder / "manifest.yaml").is_file():
        raise SystemExit(f"recovery_day_unit_bundle_folder_required: {folder}")
    scoring = folder / "scoring"
    if scoring.exists():
        raise SystemExit(f"recovery_day_unit_scoring_folder_exists: {scoring}")
    for path, text in unit["files"].items():
        target = scoring / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
    keys = {key: value for key, value in unit.items() if key != "files"}
    (scoring / "unit.yaml").write_text(yaml.safe_dump(keys, sort_keys=False), encoding="utf-8")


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
