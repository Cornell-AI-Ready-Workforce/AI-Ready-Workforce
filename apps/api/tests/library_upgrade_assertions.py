"""Whole-rubric expectations for the public Acme source shape."""

import json
from importlib.resources import files

from aiw_scoring.engine_api import ENGINE_RUBRICS
from aiw_scoring.library import library_root, load_snapshot, sha

PREFIX = 'src/aiw_research/'


def assert_upgraded_rubric(source, output):
    package = files('aiw_scoring')
    engines = [json.loads(package.joinpath(path.removeprefix(PREFIX)).read_bytes())
               for path in ENGINE_RUBRICS]
    expected = engines[ENGINE_RUBRICS.index(load_snapshot('s3')['engine_rubric']['file'])]
    original = json.loads(source['files'][source['rubric']])
    custom = [row for row in original['items']
              if row['id'] not in {item['id'] for engine in engines for item in engine['items']}]
    expected['items'].extend(custom)
    for key in ('scenario_id', 'revision', 'protected_match'):
        if key in original:
            expected[key] = original[key]
    expected['owner_locks'] = list(dict.fromkeys([
        *expected['owner_locks'], *(lock for lock in original['owner_locks'] if lock != 'L630'), 'L672']))
    snapshot = load_snapshot('s3')
    expected['library'] = dict(snapshot=dict(
        file='src/aiw_research/schemas/library/snapshots/s3.json', block='document',
        sha256=sha((library_root() / 'snapshots/s3.json').read_bytes())),
        items={key: value for key, value in snapshot['items'].items() if key not in {'des_3', 'des_11'}})
    expected.pop('exclude_items')
    if custom:
        tiers = json.loads(package.joinpath(expected['tiers']['file'].removeprefix(PREFIX)).read_bytes())
        source_tiers = json.loads(source['files'][source['tiers']])
        tiers.update({row['id']: source_tiers[row['id']] for row in custom})
        raw = (json.dumps(tiers, indent=2) + '\n').encode()
        expected['tiers'] = dict(file=source['tiers'], block='document', sha256=sha(raw))
        assert output['files'][output['tiers']].encode() == raw
    assert json.loads(output['files'][output['rubric']]) == expected
