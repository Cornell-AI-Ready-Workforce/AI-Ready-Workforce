from __future__ import annotations

import argparse
from collections.abc import Hashable
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

import yaml

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.services.scenario_materials import (
    authored_material_content,
    validate_material_metadata,
)
from scripts.convert_materials import convert_materials_dir
from scripts.generation_tooling import (
    add_connection_arguments,
    client_from_args,
)


METADATA_SUFFIX = ".metadata.yaml"
HTML_MATERIAL_FORMATS = "html_v1"


class DuplicateKeyError(yaml.constructor.ConstructorError):
    def __init__(self, key: Any, mapping: yaml.Mark, at: yaml.Mark) -> None:
        super().__init__(
            "while constructing a mapping", mapping, f"duplicate mapping key {key!r}", at
        )
        self.key = key


# yaml.safe_load keeps the last of two equal keys without an error, so every
# authored scenario file loads with this loader. Flattening merge keys before
# scanning intentionally rejects `<<: *base` followed by an overriding duplicate key.
class DuplicateKeySafeLoader(yaml.SafeLoader):
    def construct_mapping(
        self,
        node: yaml.nodes.MappingNode,
        deep: bool = False,
    ) -> dict[Any, Any]:
        self.flatten_mapping(node)
        seen_keys: set[Any] = set()
        for key_node, _value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, Hashable):
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    "found unhashable key",
                    key_node.start_mark,
                )
            if key in seen_keys:
                raise DuplicateKeyError(key, node.start_mark, key_node.start_mark)
            seen_keys.add(key)
        return super().construct_mapping(node, deep=deep)


def load_yaml(text: str) -> Any:
    return yaml.load(text, Loader=DuplicateKeySafeLoader)


def load_material_groups(
    materials_dir: Path,
    *,
    include_file: bool = False,
    verbatim: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    """Return materials by attempt key, in file path order.

    ``include_file`` adds each material's path under its attempt folder, which a
    scenario bundle carries; source-pack payloads never include it.
    Pull verification needs the stored bytes, even for retired formats.
    All authoring paths validate and canonicalize material content.
    """
    if not materials_dir.is_dir():
        raise ValueError(f"materials directory not found: {materials_dir}")
    groups: dict[str, list[dict[str, Any]]] = {}
    content_paths = sorted(
        path
        for path in materials_dir.rglob("*")
        if path.is_file()
        and not path.name.endswith(METADATA_SUFFIX)
        # Finder and editors write hidden files such as .DS_Store. A metadata
        # path shares its content path's folders, so this skips hidden pairs too.
        and not any(
            part.startswith(".") for part in path.relative_to(materials_dir).parts
        )
    )
    if not content_paths:
        raise ValueError(f"materials directory contains no content: {materials_dir}")
    seen_ids: set[tuple[str, str]] = set()
    for content_path in content_paths:
        relative = content_path.relative_to(materials_dir)
        if len(relative.parts) < 2:
            raise ValueError(
                f"material must be nested under an attempt key: {relative}"
            )
        attempt_key = relative.parts[0]
        metadata_path = content_path.with_name(
            f"{content_path.name}{METADATA_SUFFIX}"
        )
        if not metadata_path.is_file():
            raise ValueError(
                f"material metadata missing: {metadata_path.relative_to(materials_dir)}"
            )
        try:
            metadata = load_yaml(metadata_path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ValueError(
                f"material metadata is not valid YAML: {metadata_path}: {exc}"
            ) from exc
        validate_material_metadata(metadata, metadata_path)
        material_id = str(metadata["id"]).strip()
        title = str(metadata["path"]).strip()
        if not material_id or not title:
            raise ValueError(
                f"material metadata id and path must be non-empty: {metadata_path}"
            )
        identity = (attempt_key, material_id)
        if identity in seen_ids:
            raise ValueError(
                f"duplicate material id for {attempt_key}: {material_id}"
            )
        seen_ids.add(identity)
        try:
            content = content_path.read_bytes().decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(
                f"material must be UTF-8 text for the source-pack API: {relative}"
            ) from exc
        if not verbatim:
            content = authored_material_content(content, metadata, relative)
        material_metadata = {
            key: value for key, value in metadata.items() if key != "id"
        }
        material = {
            "id": material_id,
            "title": title,
            "content": content,
            "metadata": material_metadata,
        }
        if include_file:
            material["file"] = content_path.relative_to(
                materials_dir / attempt_key
            ).as_posix()
        groups.setdefault(attempt_key, []).append(material)
    return groups


def material_groups(
    materials_dir: Path,
    *,
    material_formats: str | None,
) -> dict[str, list[dict[str, Any]]]:
    """The materials a family stores: converted to the HTML formats when its
    flow_config.material_formats is html_v1 (H34), else as authored."""
    grouped = load_material_groups(materials_dir)
    if material_formats != HTML_MATERIAL_FORMATS:
        return grouped
    with tempfile.TemporaryDirectory() as directory:
        converted = Path(directory) / "materials"
        convert_materials_dir(materials_dir, converted)
        return load_material_groups(converted)


def curate_family(
    *,
    family_id: str,
    materials_dir: Path,
    client,
    review_note: str,
    validate: bool = True,
) -> dict[str, Any]:
    grouped = load_material_groups(materials_dir)
    family = client.get(
        f"/v1/task-families/{family_id}",
        step="read task family",
    )
    family_status = family.get("status")
    allowed_statuses = {"generated", "review_changes_requested"}
    if family_status not in allowed_statuses:
        raise RuntimeError(
            f"task family {family_id} cannot synchronize materials in status "
            f"{family_status}"
        )
    attempts = (family.get("flow_config") or {}).get("attempts")
    if not isinstance(attempts, list) or not attempts:
        raise RuntimeError(
            f"task family {family_id} has no declared flow attempts"
        )
    pack_by_attempt: dict[str, str] = {}
    for attempt in attempts:
        if not isinstance(attempt, dict):
            raise RuntimeError(
                f"task family {family_id} has an invalid flow attempt"
            )
        key = attempt.get("key")
        pack_id = attempt.get("source_pack_id")
        if not isinstance(key, str) or not isinstance(pack_id, str):
            raise RuntimeError(
                f"task family {family_id} attempt is missing key/source_pack_id"
            )
        pack_by_attempt[key] = pack_id
    expected = set(pack_by_attempt)
    supplied = set(grouped)
    if supplied != expected:
        raise ValueError(
            "materials attempt directories must exactly match the family flow: "
            f"expected={sorted(expected)} supplied={sorted(supplied)}"
        )
    grouped = material_groups(
        materials_dir,
        material_formats=(family.get("flow_config") or {}).get("material_formats"),
    )

    synchronized: list[dict[str, Any]] = []
    for attempt_key in sorted(pack_by_attempt):
        pack_id = pack_by_attempt[attempt_key]
        updated = client.patch(
            f"/v1/source-packs/{pack_id}",
            step=f"synchronize source pack for {attempt_key}",
            json_payload={"materials": grouped[attempt_key]},
        )
        approved = client.post(
            f"/v1/source-packs/{pack_id}/approve",
            expected_status=200,
            step=f"approve source pack for {attempt_key}",
            json_payload={"review_note": review_note},
        )
        synchronized.append(
            {
                "attempt_key": attempt_key,
                "source_pack_id": pack_id,
                "material_count": len(grouped[attempt_key]),
                "status": approved.get("status"),
                "approved_by": approved.get("approved_by"),
                "updated_at": updated.get("updated_at"),
            }
        )

    result = {
        "task_family_id": family_id,
        "materials_dir": str(materials_dir),
        "source_packs": synchronized,
    }
    if validate:
        validator_report = client.post(
            f"/v1/task-families/{family_id}/data-pack/validate",
            expected_status=200,
            step="validate curated data pack",
        )
        if validator_report.get("valid") is not True:
            raise RuntimeError(
                "curated data-pack validation failed: "
                f"{validator_report.get('error')}"
            )
        result["validator_report"] = validator_report
    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Synchronize local curated materials into every source pack "
            "declared by a generated task family."
        )
    )
    parser.add_argument("--family", required=True, help="Task family id")
    parser.add_argument(
        "--dir",
        required=True,
        type=Path,
        help="Materials directory grouped by attempt key",
    )
    parser.add_argument(
        "--review-note",
        default=(
            "Authenticated operator synchronized and approved local assessment "
            "materials."
        ),
    )
    add_connection_arguments(parser)
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        result = curate_family(
            family_id=args.family,
            materials_dir=args.dir.resolve(),
            client=client_from_args(args),
            review_note=args.review_note,
        )
    except (RuntimeError, ValueError) as exc:
        print(f"curate-sync failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
