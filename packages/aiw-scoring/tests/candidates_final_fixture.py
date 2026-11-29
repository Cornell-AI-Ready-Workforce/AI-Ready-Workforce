"""Synthetic ID-only inputs for the final-state protocol."""

import json
from dataclasses import replace
from functools import cache

from candidates_fixture import request as legacy_request
from candidates_fixture import schema

from aiw_scoring.candidate_table import ITEM_LISTS
from aiw_scoring.candidates import BUILDERS
from aiw_scoring.rubric import SCHEMAS, load_rubric


@cache
def rubric():
    return load_rubric(SCHEMAS / 'study1-draft15.json')


def wire():
    return json.loads((SCHEMAS.parent / 'steps_v6/discernment-d15-rows.schema.json').read_bytes())


def row(act, **values):
    return dict(act=act, **dict.fromkeys(ITEM_LISTS, False), dis_things=[], dis_hand_edit=False,
                dis_unreasoned_edits=[]) | values


def answer(*rows, state='right', item='T1', act='R3'):
    return dict(dis_rows=list(rows), dis_final=[dict(item=item, state=state, act=act)],
                cannot_assess_items=[], flag=dict(acts=[], reason='', direction=None, raised=False),
                certainty=1)


def request(entries='A1:ai_change R3 M5 S'):
    trace = encoded_trace(entries)
    req = legacy_request(trace)
    return replace(req, candidates=BUILDERS['discernment_table'](trace))


def validate(req, value):
    from aiw_scoring.engine_runner import validator

    return validator(req, schema(), wire=wire())(json.dumps(value))


def for_world(world, root):
    from binding_fixture import write_binding
    from test_engine_score import facts_for

    from aiw_scoring.rubric_derivation import thaw
    from aiw_scoring.scenario_binding import load_binding

    source = thaw(world[0].binding.specification['tier_source'])
    source['revision'] = 'draft_15'
    source['sha256'] = rubric().specification['derivation']['tiers']['sha256']
    binding = load_binding(write_binding(
        root, {task: facts_for(task) for task in (1, 2)}, source_exclusions=[],
        rubric_revision='draft_15', tier_source=source,
    ), root=root)
    return load_rubric(SCHEMAS / 'study1-draft15.json', binding=binding)


def encoded_trace(entries):
    kinds = dict(M='person_message', A='ai_message', R='ai_revision', F='opened',
                 X='ai_no_reply', C='person_stop', P='platform_prompt', D='deliverable_choice',
                 S='submission', **{'?': 'missing'})
    result = []
    for token in entries.split():
        act, _, kind = token.partition(':')
        result.append(dict(id=act, kind=kind or kinds[act[0]]))
    return result

