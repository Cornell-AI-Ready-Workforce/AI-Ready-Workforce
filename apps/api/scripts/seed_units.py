"""Read a local seed folder's scoring unit and reject missing units before import.

A family without a scoring unit cannot publish, activate or launch (scoring_unit_required).
A Recovery Day folder gets its unit from build_recovery_day_unit.py.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

# The package binding id (aiw_scoring schemas/rubrics/study1-binding.json) that a Recovery Day manifest pins.
RECOVERY_DAY_BINDING = "study1"


def require_folder_unit(folder: Path, bundle: Mapping[str, Any]) -> dict[str, Any]:
    """The unit of the bundle read from folder; refuse a bundle without one."""
    if "scoring" in bundle:
        return dict(bundle["scoring"])
    binding = (bundle["manifest"].get("flow_config") or {}).get("scoring_binding") or {}
    if binding.get("id") == RECOVERY_DAY_BINDING:
        raise ValueError(
            f"scoring_unit_required: the Recovery Day folder {folder} has no scoring/ folder. Write its unit with "
            f"`uv run python apps/api/scripts/build_recovery_day_unit.py {folder}`, then seed again."
        )
    raise ValueError(f"scoring_unit_required: the seed folder {folder} has no scoring/ folder with its unit.")


def folder_unit(folder: Path) -> dict[str, Any]:
    """The unit in a folder's scoring/ folder, as aiw_ops reads it into a bundle."""
    from scripts import aiw_ops  # noqa: F401 (puts aiw_ops_lib on the path)
    from aiw_ops_lib.scenario_bundles import read_folder

    return require_folder_unit(folder, read_folder(folder))
