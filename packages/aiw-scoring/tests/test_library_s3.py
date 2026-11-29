"""The fixed Discernment contract and legacy snapshot preimages are independent of choices."""

import json

import pytest
from library_fixture import acme_files
from test_draft15_contract import unit_files
from unit_fixture import BINDING, RUBRIC

from aiw_scoring.candidates_final import SIX_ITEMS
from aiw_scoring.engine_request import build_messages, build_request
from aiw_scoring.engine_score import check_facts, facts_overlay
from aiw_scoring.library import check_snapshot, library_root, load_entries, load_snapshot, sha
from aiw_scoring.unit import RubricError, compile_unit


def plain_files(protected=False):
    files = unit_files()
    if protected:
        value = json.loads(files[RUBRIC])
        files = acme_files()
        files.pop('scenario/acme_ferry-rubric.json')
        binding = json.loads(files.pop('scenario/acme_ferry-binding.json'))
        value['scenario_id'] = binding['scenario_id']
        binding['rubric_revision'] = binding['tier_source']['revision'] = value['revision']
        binding['tier_source']['sha256'] = value['tiers']['sha256']
        files.update({RUBRIC: json.dumps(value), BINDING: json.dumps(binding)})
    return files


def selected_files(removed=(), *, protected=False):
    files = plain_files(protected)
    value = json.loads(files[RUBRIC])
    value.pop('exclude_items')
    snapshot = load_snapshot('s3')
    value['library'] = dict(snapshot=dict(
        file='src/aiw_research/schemas/library/snapshots/s3.json', block='document',
        sha256=sha((library_root() / 'snapshots/s3.json').read_bytes())),
        items={key: digest for key, digest in snapshot['items'].items() if key not in removed})
    files[RUBRIC] = json.dumps(value)
    return files


def request(unit, dim, *, task):
    facts = check_facts(unit.rubric, task, unit.facts[task], facts_overlay(unit.binding))
    # Use the existing synthetic packet; no fixture text is authored here.
    from draft7_run_fixture import TEXT

    messages = build_messages(unit.rubric, dim, facts, TEXT)
    return build_request(unit.rubric, dim, messages, facts=facts, model='probe', nonce='probe')


def test_s3_snapshot_and_six_item_inventory():
    snapshot = load_snapshot('s3')
    check_snapshot(load_entries(snapshot=snapshot), snapshot)
    unit = compile_unit(selected_files(), RUBRIC, BINDING)
    assert set(unit.rubric.inventory()['scored']['discernment']) == SIX_ITEMS


@pytest.mark.parametrize('protected', [False, True])
@pytest.mark.parametrize('task', [1, 2])
@pytest.mark.parametrize('dimension', ['description', 'delegation', 'discernment', 'diligence'])
def test_all_items_match_non_library_request(dimension, task, protected):
    plain = compile_unit(plain_files(protected), RUBRIC, BINDING)
    selected = compile_unit(selected_files(protected=protected), RUBRIC, BINDING)
    facts = check_facts(plain.rubric, task, plain.facts[task], facts_overlay(plain.binding))
    assert bool(facts['must_not_share']) == protected
    assert request(selected, dimension, task=task) == request(plain, dimension, task=task)


@pytest.mark.parametrize('removed', [{'des_3'}, {'del_5'}, {'dil_1'}, {'dil_4','dil_5','dil_10'}])
@pytest.mark.parametrize('protected', [False, True])
@pytest.mark.parametrize('task', [1, 2])
def test_other_dimension_choices_keep_discernment_bytes(removed, task, protected):
    full = compile_unit(selected_files(protected=protected), RUBRIC, BINDING)
    cut = compile_unit(selected_files(removed, protected=protected), RUBRIC, BINDING)
    assert request(cut, 'discernment', task=task) == request(full, 'discernment', task=task)


@pytest.mark.parametrize('item', sorted(SIX_ITEMS))
def test_s3_cannot_drop_one_discernment_item(item):
    with pytest.raises(RubricError, match='^unit_discernment_set_locked$'):
        compile_unit(selected_files({item}), RUBRIC, BINDING)


@pytest.mark.parametrize('item', ['dis_8', 'dis_9', 'dis_10', 'dis_13'])
def test_s3_cannot_add_old_discernment_items(item):
    files = selected_files()
    value = json.loads(files[RUBRIC])
    value['library']['items'][item] = '0' * 64
    files[RUBRIC] = json.dumps(value)
    with pytest.raises(RubricError, match="^unit_discernment_set_locked$"):
        compile_unit(files, RUBRIC, BINDING)


def test_legacy_body_hashes_ignore_new_engine_bodies():
    for name in ('s1', 's2'):
        snapshot = load_snapshot(name)
        check_snapshot(load_entries(snapshot=snapshot), snapshot)
