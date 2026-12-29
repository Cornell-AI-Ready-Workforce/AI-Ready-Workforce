"""Read authored material files for scenario bundles and family curation."""

from __future__ import annotations

from collections.abc import Hashable
from pathlib import Path
from typing import Any

import yaml

from app.services.scenario_materials import (
    authored_material_content,
    validate_material_metadata,
)


METADATA_SUFFIX = ".metadata.yaml"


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


def require_plain_path(path: Path, inside: Path) -> None:
    if path.is_symlink():
        raise ValueError(f"{path} is a symbolic link; put the file or folder itself in the bundle.")
    if not path.resolve().is_relative_to(inside):
        raise ValueError(f"{path} resolves outside {inside}.")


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
    require_plain_path(materials_dir, materials_dir.parent.resolve())
    if not materials_dir.is_dir():
        raise ValueError(f"materials directory not found: {materials_dir}")
    groups: dict[str, list[dict[str, Any]]] = {}
    inside = materials_dir.resolve()
    content_paths = []
    for path in sorted(materials_dir.rglob("*")):
        # Finder and editors write hidden files such as .DS_Store.
        if any(part.startswith(".") for part in path.relative_to(materials_dir).parts):
            continue
        require_plain_path(path, inside)
        if path.is_file() and not path.name.endswith(METADATA_SUFFIX):
            content_paths.append(path)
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
        except UnicodeDecodeError as exc:
            raise ValueError(
                f"material metadata must be UTF-8 text: {metadata_path}"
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
