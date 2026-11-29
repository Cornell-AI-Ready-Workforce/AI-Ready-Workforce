"""Draft 15 opts into new Discernment bytes without changing other dimensions."""

import json

import pytest
import test_engine_score
from candidates_final_fixture import rubric, wire
from draft7_run_fixture import TEXT
from rubric_fixture import copy_references, inline_document, repin

from aiw_scoring.engine_request import build_messages, build_request
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric import SCHEMAS, RubricError, _block, _package_root, _read, load_rubric
from aiw_scoring.rubric_schemas import wire_schema
from aiw_scoring.step_prompts_v6 import study1_facts

score_world = test_engine_score.world


@pytest.mark.parametrize('task', [1, 2])
@pytest.mark.parametrize('present', [False, True])
def test_d15_render_contract(task, present):
    facts = facts_for(task, present)
    spec = rubric()
    before = generate_prompts(load_rubric(SCHEMAS / 'study1-draft13.json'), facts)
    after = generate_prompts(spec, facts)
    assert after.template == before.template
    for dim in ('description', 'delegation', 'diligence'):
        assert after.instructions[dim] == before.instructions[dim]
        assert after.schemas[dim] == before.schemas[dim]
        assert after.render(dim, facts_sheet=b'', packet=b'') == before.render(
            dim, facts_sheet=b'', packet=b'')
        old = load_rubric(SCHEMAS / 'study1-draft13.json')
        messages = build_messages(spec, dim, facts, TEXT)
        assert messages == build_messages(old, dim, facts, TEXT)
        request = build_request(spec, dim, messages, facts=facts, model='m', nonce='n')
        assert request == build_request(old, dim, messages, facts=facts, model='m', nonce='n')
    raw = spec.prose['discernment_dis2'] + spec.prose['discernment_dis2_output']
    expected = raw
    if present:
        from aiw_scoring.rubric_generation import generation_plan

        plan = next(row for row in generation_plan(spec)['dimensions']
                    if row['dimension'] == 'discernment')
        replacements = [(row['range'], plan['sections'][i - 1]['block'])
                        for i, row in enumerate(plan['sections'])
                        if row['when'] == 'no_must_not_share']
        for (start, end), block in reversed(replacements):
            expected = expected[:start] + _block(spec.prose['protected'], block) + expected[end:]
    assert after.instructions['discernment'] == expected
    assert after.schemas['discernment'] == before.schemas['discernment']
    messages = build_messages(spec, 'discernment', facts, TEXT)
    body = build_request(spec, 'discernment', messages, facts=facts, model='m', nonce='n')
    assert body['response_format']['json_schema']['schema'] == wire_schema(wire())
    assert body['reasoning_effort'] == 'high'
    assert '<candidates>\n' in messages[0]['content']


def test_changed_flag_property_refuses(tmp_path):
    document = json.loads((SCHEMAS / 'study1-draft15.json').read_bytes())
    copy_references(document, tmp_path)
    copy_references(json.loads((tmp_path / document['base']['file']).read_bytes()), tmp_path)
    copy_references(inline_document(), tmp_path)
    pin = document['candidates_contract']['rows']
    rows = json.loads((tmp_path / pin['file']).read_bytes())
    rows['properties']['flag']['properties']['raised']['type'] = 'string'
    repin(tmp_path, pin, json.dumps(rows).encode())
    path = tmp_path / 'rubric.json'
    path.write_text(json.dumps(document))
    with pytest.raises(RubricError, match='^candidates_rows_fields$'):
        load_rubric(path, root=tmp_path)


@pytest.mark.parametrize('draft', ['draft13', 'draft13-l630', 'draft15'])
def test_effort_policy_is_unchanged(draft):
    facts = facts_for(1, False)
    spec = load_rubric(SCHEMAS / f'study1-{draft}.json')
    messages = build_messages(spec, 'discernment', facts, TEXT)
    with pytest.raises(ValueError, match='^reasoning_effort_not_allowed$'):
        build_request(spec, 'discernment', messages, facts=facts, model='m', nonce='n',
                      reasoning_effort='medium')


@pytest.mark.parametrize('task', [1, 2])
@pytest.mark.parametrize('effort', ['high', 'xhigh'])
def test_engine_selects_d15_validator_and_wire(task, effort, score_world, tmp_path):
    from candidates_final_fixture import answer, for_world, row

    from aiw_scoring.candidates_final import build_table, render_block
    from aiw_scoring.engine_runner import Response
    from aiw_scoring.rating_packet import parse_packet

    bodies = []

    class Rows:
        def send(self, raw):
            body = json.loads(raw)
            bodies.append(body)
            block = body['messages'][0]['content'].split('<candidates>\n', 1)[1]
            block = block.split('\n</candidates>')[0]
            acts = [] if block == 'none' else [line.split(':', 1)[0] for line in block.splitlines()]
            value = answer(*(row(act) for act in acts))
            value['dis_final'] = []
            envelope = dict(choices=[dict(message=dict(content=json.dumps(value)))])
            return Response(200, json.dumps(envelope).encode())

    key = next(key for key, (records, _) in score_world[2].items() if records.task == task)
    spec = for_world(score_world, tmp_path)
    restored = {dim: dict(level=None, lower_bound=None)
                for dim in ('description', 'delegation', 'diligence')}
    scored = test_engine_score.score(score_world, key, Rows(), rubric=spec, reasoning_effort=effort,
                                    restored=restored, max_workers=1)
    assert scored.runs['discernment'].failure is None
    assert len(bodies) == 1
    assert bodies[0]['reasoning_effort'] == effort
    assert bodies[0]['response_format']['json_schema']['schema'] == wire_schema(wire())
    block = render_block(build_table(parse_packet(scored.packet.text)['trace'])).decode()
    assert f'<candidates>\n{block}\n</candidates>' in bodies[0]['messages'][0]['content']
    assert 'dis_rows' not in scored.runs['discernment'].answer
    assert scored.cells['discernment'] is not None


def test_d15_unit_uses_package_rubric():
    from unit_fixture import BINDING, RUBRIC, recovery_day_files

    from aiw_scoring.unit import compile_unit

    files = recovery_day_files()
    files[RUBRIC] = (SCHEMAS / 'study1-draft15.json').read_bytes().decode()
    binding = json.loads(files[BINDING])
    binding['rubric_revision'] = binding['tier_source']['revision'] = 'draft_15'
    binding['tier_source']['sha256'] = rubric().specification['derivation']['tiers']['sha256']
    files[BINDING] = json.dumps(binding)
    compiled = compile_unit(files, RUBRIC, BINDING)
    assert compiled.rubric.specification['revision'] == 'draft_15'


def facts_for(task, present):
    raw = _read(_package_root(), f'rating/facts-sheet-v1-task{task}.json')
    facts = study1_facts(json.loads(raw))
    facts['must_not_share'] = [dict(id='P1', markers=['P1'])] if present else []
    return facts
