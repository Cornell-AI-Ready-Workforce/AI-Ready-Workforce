"""ID-only rows and context for the candidates protocol tests."""

from functools import cache

from aiw_scoring.candidates_final import build_table
from aiw_scoring.engine_runner import DimensionRequest
from aiw_scoring.evidence_context import build_code_facts
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric import SCHEMAS, load_rubric
from aiw_scoring.step_context import ai_failure_context


@cache
def rubric():
    return load_rubric(SCHEMAS / 'study1-draft13.json')



def facts():
    return dict(task=1, things_that_matter=[dict(items=[dict(id='T1'), dict(id='T2')])],
                requirements=[], open_choices=[], material_gaps=[], sources=[],
                must_not_share=[], person_only_steps=[])


def request(trace):
    trace = [dict(entry, answers='M2', label='') if entry['kind'] == 'ai_no_reply'
             else dict(entry, label='')
             for entry in trace]
    context = ai_failure_context(dict(trace=trace))
    context['code_facts'] = build_code_facts(rubric(), dict(trace=trace), facts())
    context.update(packet_ids=list(context['act_positions']), present_final_ids=['R3'],
                   missing_final_refs=[], missing_refs=[])
    return DimensionRequest('discernment', 'm', 'high', facts(), context, 'draft_11',
                            candidates=build_table(trace))


def schema():
    return generate_prompts(rubric(), facts()).schemas['discernment']

