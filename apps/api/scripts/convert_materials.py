#!/usr/bin/env python
"""Convert a materials directory to the HTML formats (H34).

Contract: architecture/instruments-and-evidence.md § Material formats. Usage::

    uv run python apps/api/scripts/convert_materials.py <materials-directory> <output-directory>

The output directory is a copy of the materials directory in which every material that
app.content.material_conversion converts holds its converted body and metadata, under the same
file name. A converted source has no script, so the converter stamps it without a browser load. A
reviewer key's catalog quotes of a converted source move onto its text projection.
The authoring tools run the same conversion for a family whose flow_config.material_formats is html_v1.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys

import yaml

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.content.material_blocks import MaterialConversionError
from app.content.material_conversion import convert_material, converted_mode, reanchored_catalog
from app.core.source_html import extract_source_text, render_source_text

METADATA_SUFFIX = ".metadata.yaml"


def convert_materials_dir(source: Path, target: Path) -> list[Path]:
    """Write the converted copy and return the converted sources, each carrying its stamp."""
    if target.exists():
        raise ValueError(f"output directory exists: {target}")
    shutil.copytree(source, target)
    sources: list[Path] = []
    texts: dict[str, dict[str, str]] = {}  # attempt key -> converted source id -> its text projection
    for metadata_path in sorted(target.rglob(f"*{METADATA_SUFFIX}")):
        metadata = yaml.safe_load(metadata_path.read_text(encoding="utf-8"))
        if not isinstance(metadata, dict) or "id" not in metadata:
            continue  # the material loader refuses this metadata with its own message
        material = {key: value for key, value in metadata.items() if key != "id"}
        if converted_mode(str(metadata["id"]), material) is None:
            continue
        content_path = metadata_path.with_name(metadata_path.name.removesuffix(METADATA_SUFFIX))
        body, converted = convert_material(str(metadata["id"]), str(metadata.get("path", "")),
                                           content_path.read_text(encoding="utf-8"), material)
        content_path.write_text(body, encoding="utf-8")
        metadata_path.write_text(yaml.safe_dump({"id": metadata["id"], **converted}, sort_keys=False,
                                                allow_unicode=True), encoding="utf-8")
        if converted["content_mode"] == "source_html_v1":
            sources.append(content_path)
            attempt = metadata_path.relative_to(target).parts[0]
            texts.setdefault(attempt, {})[str(metadata["id"])] = render_source_text(extract_source_text(body))
    # The catalog check reads the converted text, so quotes of converted sources move onto it.
    for metadata_path in sorted(target.rglob(f"*{METADATA_SUFFIX}")):
        metadata = yaml.safe_load(metadata_path.read_text(encoding="utf-8"))
        attempt = metadata_path.relative_to(target).parts[0]
        if not isinstance(metadata, dict) or attempt not in texts:
            continue
        try:
            reanchored = reanchored_catalog(metadata, texts[attempt])
        except MaterialConversionError as exc:
            raise MaterialConversionError(f"{exc}:{metadata.get('id')}") from exc
        if reanchored is not None:
            metadata_path.write_text(yaml.safe_dump(reanchored, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return sources


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert materials to the HTML formats.")
    parser.add_argument("materials", type=Path, help="Materials directory grouped by attempt key")
    parser.add_argument("output", type=Path, help="New directory for the converted copy")
    args = parser.parse_args()
    try:
        sources = convert_materials_dir(args.materials.resolve(), args.output.resolve())
    except ValueError as exc:
        print(f"convert-materials failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"output": str(args.output.resolve()), "stamped_sources": [str(path) for path in sources]},
                     indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
