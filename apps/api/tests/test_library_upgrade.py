"""Custom scenario definitions survive an admitted engine upgrade."""

import json
from types import SimpleNamespace

import yaml
from aiw_scoring.library import sha

from scripts import aiw_ops  # noqa: F401
from scripts import build_library_unit as build
from aiw_ops_lib import scenario_check
from library_upgrade_assertions import assert_upgraded_rubric
from test_build_library_unit import compiled, source_bundle, unit_at
from test_scoring_unit_checks import NEW_ITEM, PHRASED, TIERS, WORDING

__all__ = ['source_bundle']


def test_custom_item_and_tier_survive_whole_rubric_upgrade(source_bundle, tmp_path):
    source = unit_at(source_bundle)
    rubric = json.loads(source['files'][source['rubric']])
    item = dict(next(row for row in rubric['items'] if row['id'] == 'dil_9'), id=NEW_ITEM)
    rubric['items'].append(item)
    # L630 is valid on this source; the upgrade must replace it with L672.
    from importlib.resources import files

    engine = json.loads(files('aiw_scoring').joinpath('schemas/rubrics/study1-draft13-l630.json').read_bytes())
    rubric['base'] = engine['base']
    rubric['description_contract']['generation'] = engine['description_contract']['generation']
    rubric['owner_locks'].append('L630')
    tiers = json.loads(files('aiw_scoring').joinpath('schemas/rubrics/study1-draft13-tiers.json').read_bytes())
    tiers[NEW_ITEM] = dict(tier='hard', guess=True)
    raw = json.dumps(tiers)
    rubric['tiers'] = dict(file=TIERS, block='document', sha256=sha(raw.encode()))
    binding = json.loads(source['files'][source['binding']])
    binding['tier_source']['sha256'] = sha(raw.encode())
    root = source_bundle / 'scoring'
    (root / source['rubric']).write_text(json.dumps(rubric))
    (root / source['binding']).write_text(json.dumps(binding))
    (root / TIERS).write_text(raw)
    (root / WORDING).write_text(json.dumps({NEW_ITEM: PHRASED}))
    metadata = yaml.safe_load((root / 'unit.yaml').read_bytes())
    metadata.update(tiers=TIERS, wording=WORDING)
    (root / 'unit.yaml').write_text(yaml.safe_dump(metadata))
    source = unit_at(source_bundle)
    resolved = compiled(source)
    manifest = yaml.safe_load((source_bundle / 'manifest.yaml').read_bytes())
    manifest['flow_config']['scoring_binding'].update(
        id=resolved.binding_id, binding_sha256=resolved.binding_sha256, facts_sha256=resolved.facts_sha256)
    (source_bundle / 'manifest.yaml').write_text(yaml.safe_dump(manifest))
    assert scenario_check.check(SimpleNamespace(dir=source_bundle))['ok'] is True
    output = tmp_path / 'upgraded'
    assert build.main([str(source_bundle), str(output), 'acme_hr_v9']) == 0
    assert_upgraded_rubric(source, unit_at(output))
    assert scenario_check.check(SimpleNamespace(dir=output))['ok'] is True
