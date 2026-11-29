"""The scoring unit that a local seed tool gives a family it publishes or launches.

A family without a scoring unit cannot publish, activate or launch (scoring_unit_required). A seed folder holds its
unit in scoring/, and folder_unit reads it as aiw_ops reads it into a bundle, so a family that a seed imports
(seed_bundles) and a family that it mints (mint_family) carry the same unit. Only a bundle import stores a unit
through the API, so mint_family stores the unit on the minted family directly, before curation validates it, as
the test pipeline client does (apps/api/tests/pipeline_test_client.py). A folder without scoring/ is refused before
any import or mint; a Recovery Day folder gets its unit from build_recovery_day_unit.py.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import UUID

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


def mint_family(
    *, manifest_path: Path, client, tenant_id: str, poll_deadline_seconds: float, poll_interval: float
) -> tuple[str, dict[str, Any]]:
    """Mint the manifest's family, store its folder's unit on it, and return the family id and the family read.

    The seed runs in process with the API database; tenant_id is the organization of client's token."""
    from app.core.principal_context import PrincipalContext, with_principal
    from app.repositories.runtime import case_repository
    from app.schemas.scoring_units import ScoringUnit
    from scripts.mint_variant import mint_variant

    # Before the mint, so a folder without a valid unit mints nothing.
    unit = ScoringUnit.model_validate(folder_unit(manifest_path.parent))
    minted = mint_variant(manifest_path=manifest_path, client=client, poll_deadline_seconds=poll_deadline_seconds,
                          poll_interval=poll_interval, idempotency_suffix=None)
    family_id = str(minted["task_family_id"])
    # The family row is under forced RLS, so the write runs as the organization.
    with with_principal(PrincipalContext(tenant_id, "local-seed", "staff", ("admin",))):
        family = case_repository.get_task_family(UUID(family_id))
        if family is None:
            raise RuntimeError(f"minted family {family_id} is not in organization {tenant_id}")
        case_repository.save_task_family(family.model_copy(update={"scoring_unit": unit}))
    return family_id, client.get(f"/v1/task-families/{family_id}", step="read the minted family")
