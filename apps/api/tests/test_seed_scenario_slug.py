"""Exercise scenario identity through the seed and assignment routes."""
import importlib.util
import shutil
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from pipeline_test_client import _TestPipelineClient
from scenario_bundle_fixtures import SMOKE, revisions
from scripts import seed_bundles
from scripts.seed_bundles import seed_bundle
from test_seed_bundles import _change_duration, _counts


@pytest.mark.parametrize("smoke", [False, True])
def test_same_named_folders_keep_separate_assignments(client, operator_headers, admin_headers, tmp_path, smoke):
    operator = _TestPipelineClient(client, operator_headers)
    admin = _TestPipelineClient(client, admin_headers)
    first = shutil.copytree(SMOKE, tmp_path / "first" / "bundle")
    second = shutil.copytree(SMOKE.parent / "deck-smoke", tmp_path / "second" / "bundle")

    def seed(folder):
        return seed_bundle(operator, folder / "manifest.yaml", "tenant_a", admin=admin, smoke=smoke)

    one = seed(first)
    two = seed(second)
    again = seed(first)
    assert one["scenario_id"] != two["scenario_id"]
    assert again == one
    active = operator.get("/v1/operator/organizations/tenant_a/scenarios", step="read both pins")["items"]
    assert {item["id"] for item in active} == {one["id"], two["id"]}
    for item in (one, two):
        assert len(revisions(item["scenario_id"])) == 1


def _checkout_seed(root):
    # Each concurrent runner has its own checkout root and the same relative scenario path.
    spec = importlib.util.spec_from_file_location("checkout_seed", seed_bundles.__file__)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.REPO_ROOT = root
    return module.seed_bundle


def test_external_seed_keeps_its_identity_when_the_checkout_moves(client, operator_headers, admin_headers, tmp_path):
    operator = _TestPipelineClient(client, operator_headers)
    admin = _TestPipelineClient(client, admin_headers)
    folder = shutil.copytree(SMOKE, tmp_path / "external" / ("a" * 200))
    first = _checkout_seed(tmp_path / "first")(operator, folder / "manifest.yaml", "tenant_a", admin=admin)
    again = _checkout_seed(tmp_path / "moved")(operator, folder / "manifest.yaml", "tenant_a", admin=admin)
    assert again == first
    assert len("seed-import-" + first["scenario_slug"]) <= 128


@pytest.mark.parametrize('changed', [False, True])
def test_concurrent_seeders_share_one_revision_and_assignment(
    client, operator_headers, admin_headers, tmp_path, changed,
):
    operator, admin = _TestPipelineClient(client, operator_headers), _TestPipelineClient(client, admin_headers)
    first_root, second_root = tmp_path / 'first', tmp_path / 'second'
    folder = shutil.copytree(SMOKE, first_root / 'scenarios' / 'bundle')
    first_seed = _checkout_seed(first_root)
    second_seed = _checkout_seed(second_root)
    if changed:
        first_seed(operator, folder / 'manifest.yaml', 'tenant_a', admin=admin)
        _change_duration(folder)
    other = shutil.copytree(folder, second_root / 'scenarios' / 'bundle')
    ready = Barrier(2, timeout=10)
    post = operator.post

    def post_together(path, **kwargs):
        if path.endswith('/push' if changed else '/import') and not kwargs['json_payload'].get('dry_run'):
            ready.wait()
        return post(path, **kwargs)

    operator.post = post_together
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [
            pool.submit(first_seed, operator, folder / 'manifest.yaml', 'tenant_a', admin=admin),
            pool.submit(second_seed, operator, other / 'manifest.yaml', 'tenant_a', admin=admin),
        ]
        first, second = [call.result() for call in calls]
    assert first == second
    assert _counts(client, operator_headers) == (1, 1)
    assert len(revisions(first['scenario_id'])) == first['source_version'] == (2 if changed else 1)
