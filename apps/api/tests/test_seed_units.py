"""Local seed tools give a family they import or mint the unit in the folder's scoring/ (scripts/seed_units.py)."""
from __future__ import annotations

import shutil
from pathlib import Path
from runpy import run_path

import pytest
import yaml
from scenario_bundle_fixtures import SMOKE
from scripts.seed_bundles import import_seed
from scripts import seed_units
from scripts.seed_units import folder_unit

# The scale catalog runs feedback chat, which needs two tasks: the e2e two-attempt copy of generator-smoke.
derive = run_path(str(Path(__file__).resolve().parents[3] / "apps/app/tests/support/two_attempt_manifest.py"))["derive"]


class _NoApi:
    def __getattr__(self, name):
        raise AssertionError(f"the seed called the API ({name})")


def _folder_without_scoring(tmp_path, binding_id: str):
    folder = tmp_path / binding_id
    shutil.copytree(SMOKE, folder, ignore=shutil.ignore_patterns("scoring"))
    manifest = yaml.safe_load((folder / "manifest.yaml").read_text(encoding="utf-8"))
    manifest["flow_config"]["scoring_binding"]["id"] = binding_id
    (folder / "manifest.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    return folder


def test_a_folder_without_scoring_is_refused_before_any_call(tmp_path):
    recovery_day = _folder_without_scoring(tmp_path, "study1")
    hint = rf"^scoring_unit_required: the Recovery Day folder {recovery_day} has no scoring/ folder\. .*" \
           rf"`uv run python apps/api/scripts/build_recovery_day_unit\.py {recovery_day}`"
    with pytest.raises(ValueError, match=hint):
        import_seed(_NoApi(), recovery_day, slug="seed-recovery-day")
    with pytest.raises(ValueError, match=hint):
        seed_units.mint_family(manifest_path=recovery_day / "manifest.yaml", client=_NoApi(), tenant_id="tenant_a",
                               poll_deadline_seconds=1, poll_interval=0)
    other = _folder_without_scoring(tmp_path, "generator_smoke")
    with pytest.raises(ValueError, match=rf"^scoring_unit_required: the seed folder {other} has no scoring/"):
        import_seed(_NoApi(), other, slug="seed-other")


def test_the_scale_catalog_mints_a_family_with_the_folder_unit_that_launches(client, tmp_path):
    from app.core.principal_context import PrincipalContext, with_principal
    from app.repositories.runtime import case_repository
    from scripts import scale_workload

    manifest = derive(tmp_path / "two-attempt")
    catalog = scale_workload.create_catalog(client, "scale-0", manifest)
    launched = scale_workload.launch(client, scale_workload.create_participant(client, catalog))
    assert launched["session_id"]
    with with_principal(PrincipalContext("scale-0", "test", "staff", ("admin",))):
        [family] = case_repository.list_task_families("scale-0")
    assert family.status == "published"
    assert family.scoring_unit.model_dump(mode="json", exclude_none=True) == folder_unit(manifest.parent)
