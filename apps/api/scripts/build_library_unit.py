"""Copy a bundle with a checked library scoring unit (L618, D18, L630).

Usage: uv run python apps/api/scripts/build_library_unit.py SOURCE_BUNDLE OUTPUT_BUNDLE VERSION_LABEL [--snapshot {s3,s4}] [--omit-dil-4]
"""

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path
from importlib.resources import files
from types import SimpleNamespace

import yaml
from aiw_scoring.engine_api import ENGINE_RUBRICS, RubricError, compile_unit, unit_sha256

from aiw_ops_lib import scenario_check
from aiw_ops_lib.core import OpsError
from scripts.library_engine_upgrade import SNAPSHOTS, repin_manifest, upgrade




class BuildRefusal(Exception):
    """A named builder refusal without source content."""


def convert(source: Path, version_label: str, snapshot: str = "s3", *, omit_dil_4: bool = False) -> tuple[dict, dict[str, bytes]]:
    raw = {path.relative_to(source).as_posix(): path.read_bytes()
           for path in source.rglob("*") if path.is_file()}
    metadata = yaml.safe_load(raw["unit.yaml"])
    dimensions = None
    if metadata["rubric"] not in ENGINE_RUBRICS:
        rubric = json.loads(raw[metadata["rubric"]])
        if "library" in rubric:
            choice = rubric["library"]
            if not isinstance(choice, dict):
                raise BuildRefusal("build_library_source_already_library")
            current = Path(choice.get("snapshot", {}).get("file", "")).stem
            if current in SNAPSHOTS:
                if SNAPSHOTS.index(current) >= SNAPSHOTS.index(snapshot):
                    raise BuildRefusal("build_library_source_already_library")
                dimensions = metadata.get("dimensions")
    if metadata["version_label"] == version_label:
        raise BuildRefusal("build_library_version_unchanged")
    unit_files = {path: value.decode("utf-8") for path, value in raw.items() if path != "unit.yaml"}
    # A fixed library source already limits its choice to the declared dimensions (L760).
    resolved = compile_unit({path: text for path, text in unit_files.items() if path != metadata.get("wording")},
                            metadata["rubric"], metadata["binding"], dimensions)
    if omit_dil_4 and (snapshot != "s4" or "diligence" not in metadata.get("dimensions", ["diligence"])):
        raise BuildRefusal("build_library_omit_dil_4_requires_s4_diligence")
    upgrade(raw, metadata, resolved, snapshot, omit_dil_4=omit_dil_4)
    metadata["version_label"] = version_label
    raw["unit.yaml"] = yaml.safe_dump(metadata, sort_keys=False).encode("utf-8")
    unit = {**metadata, "files": {path: value.decode("utf-8") for path, value in raw.items() if path != "unit.yaml"}}
    compile_unit({path: text for path, text in unit["files"].items() if path != unit.get("wording")},
                 unit["rubric"], unit["binding"], unit.get("dimensions"))
    return unit, raw


def repin_engine(rubric: dict) -> None:
    """Pin the saved pre-s3 unit for the admission test. New bundles use upgrade."""
    prefix = "src/aiw_research/"
    engine_path = ENGINE_RUBRICS[1]
    package = files("aiw_scoring")
    raw = package.joinpath(engine_path.removeprefix(prefix)).read_bytes()
    document = json.loads(raw)
    engine_pin = dict(file=engine_path, block="document", sha256=hashlib.sha256(raw).hexdigest())
    snapshots = package.joinpath("schemas/library/snapshots")
    for resource in sorted(snapshots.iterdir(), key=lambda path: path.name):
        if resource.name.endswith(".json"):
            snapshot = json.loads(resource.read_bytes())
            if snapshot.get("engine_rubric") == engine_pin:
                break
    else:
        raise BuildRefusal("build_library_engine_snapshot_missing")
    rubric["base"] = document["base"]
    rubric["description_contract"]["generation"] = document["description_contract"]["generation"]
    rubric["library"]["snapshot"] = dict(file=prefix + "schemas/library/snapshots/" + resource.name,
                                         block="document", sha256=hashlib.sha256(resource.read_bytes()).hexdigest())
    rubric["library"]["items"] = {key: snapshot["items"][key] for key in rubric["library"]["items"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("version_label")
    parser.add_argument("--snapshot", choices=SNAPSHOTS, default="s3")
    parser.add_argument("--omit-dil-4", action="store_true")
    args = parser.parse_args(argv)
    try:
        source, output = args.source.resolve(), args.output.resolve()
        if output.is_relative_to(source) or source.is_relative_to(output):
            raise BuildRefusal("build_library_output_inside_source")
        if args.output.exists() or args.output.is_symlink():
            raise BuildRefusal("build_library_output_exists")
        if not (args.source / "manifest.yaml").is_file() or not (args.source / "scoring/unit.yaml").is_file():
            raise BuildRefusal("build_library_source_not_bundle")
        unit, raw = convert(args.source / "scoring", args.version_label, args.snapshot,
                            omit_dil_4=args.omit_dil_4)
        with tempfile.TemporaryDirectory(prefix="aiw-library-check-") as temporary:
            staging = Path(temporary) / "bundle"
            shutil.copytree(args.source, staging)
            for path in (staging / "scoring").rglob("*"):
                if path.is_file() and path.relative_to(staging / "scoring").as_posix() not in raw:
                    path.unlink()
            for path, value in raw.items():
                target = staging / "scoring" / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(value)
            resolved = compile_unit({path: text for path, text in unit["files"].items()
                                     if path != unit.get("wording")}, unit["rubric"], unit["binding"],
                                    unit.get("dimensions"))
            manifest = staging / "manifest.yaml"
            manifest.write_bytes(repin_manifest(manifest.read_bytes(), resolved))
            scenario_check.check(SimpleNamespace(dir=staging))
            # Admission precedes output writes; the final rename stays on the output volume.
            with tempfile.TemporaryDirectory(prefix=".aiw-library-", dir=args.output.parent) as publication:
                ready = Path(publication) / "bundle"
                shutil.copytree(staging, ready)
                if args.output.exists() or args.output.is_symlink():
                    raise BuildRefusal("build_library_output_exists")
                ready.rename(args.output)
    except RubricError as exc:
        print(f"build_library_engine_invalid:{exc.code}", file=sys.stderr)
        return 1
    except OpsError as exc:
        print(f"build_library_bundle_invalid:{exc.api.get('error_code', 'input')}", file=sys.stderr)
        return 1
    except (OSError, yaml.YAMLError, KeyError, ValueError) as exc:
        print(f"build_library_input_invalid:{type(exc).__name__}", file=sys.stderr)
        return 1
    except BuildRefusal as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(unit_sha256(unit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
