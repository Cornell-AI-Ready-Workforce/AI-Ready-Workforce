"""Two invented sessions with official package facts and saved draft 13 answers."""

import json
from pathlib import Path

from draft7_fixture import empty
from draft7_run_fixture import TEXT
from rerun_fixture import CODE, MODEL, SESSIONS, save, save_json

from aiw_scoring.binding_resolution import resolve_binding
from aiw_scoring.candidate_table import ITEM_LISTS
from aiw_scoring.candidates_final import build_table
from aiw_scoring.engine_request import build_messages, build_request
from aiw_scoring.engine_rerun import plan_rerun
from aiw_scoring.engine_rerun_run import saved_answer_stubs
from aiw_scoring.engine_score import check_facts, facts_overlay
from aiw_scoring.hashes import digest
from aiw_scoring.rating_packet import parse_packet
from aiw_scoring.rubric import DIMENSIONS, SCHEMAS
from aiw_scoring.score_versions_pins import package_draft13
from aiw_scoring.step_context import scoring_context
from aiw_scoring.step_derive import derive
from aiw_scoring.step_markers_v6 import required_markers
from aiw_scoring.version_pins import SHEETS

SOURCE = "official-r1"
RUBRIC = SCHEMAS / "study1-draft15.json"


def prepare(root, monkeypatch):
    from aiw_scoring import engine_rerun_run

    monkeypatch.setattr(engine_rerun_run, "provenance", lambda: dict(CODE))
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    package = package_draft13()
    binding = resolve_binding('study1', binding_sha256=package.pins['binding_sha256'],
                              facts_sha256=package.pins['facts_sha256']).binding
    pins = dict(index=save(root / "index.csv", b"synthetic\n"), facts={},
                effective_facts={}, packets={}, description_requests={})
    tasks, contexts = {}, {}
    for task, sid in enumerate(SESSIONS[:2], 1):
        from aiw_scoring.rubric import _package_root, _read

        raw = _read(_package_root(), SHEETS[task])
        facts = check_facts(package.rubric, task, json.loads(raw), facts_overlay(binding))
        pins['facts'][str(task)] = save(root / 'facts' / f'facts-sheet-v1-task{task}.json', raw)
        pins['effective_facts'][str(task)] = digest(json.dumps(facts, sort_keys=True).encode())
        folder = root / 'packets' / sid
        pins['packets'][sid] = {'packet.md': save(folder / 'packet.md', TEXT.encode()),
                                'facts-sheet.json': save(folder / 'facts-sheet.json', raw)}
        context = contexts[sid] = scoring_context(parse_packet(TEXT), facts)
        context['packet_ids'] = [*context['act_positions'], *context.get('missing_refs', [])]
        tasks[sid] = task
        messages = build_messages(package.rubric, 'description', facts, TEXT)
        body = build_request(package.rubric, 'description', messages, facts=facts,
                             model=MODEL, reasoning_effort='high', nonce='')
        pins['description_requests'][sid] = digest(json.dumps(body).encode())
        for dim in DIMENSIONS:
            answer = empty(dim)
            if dim == 'description':
                answer['des_off_topic'] = []
            answer['cannot_assess_items'] = [dict(item=item, reason=reason, ref=ref, note='')
                for item, (reason, ref) in required_markers(
                    dim, answer, facts, context, scorer='draft_11').items()]
            save_json(root / SOURCE / 'answers' / sid / f'{dim}.r1.json', answer)
            save_json(root / SOURCE / 'derived' / sid / f'{dim}.r1.json',
                      derive(dim, answer, facts, 2, 6, context))
        table = build_table(parse_packet(TEXT)['trace'])
        wire = dict(dis_rows=[dict(act=act, **dict.fromkeys(ITEM_LISTS, False), dis_things=[],
                                   dis_hand_edit=False, dis_unreasoned_edits=[])
                             for act, _ in table.rows],
                    dis_final=[], cannot_assess_items=[], certainty=1,
                    flag=dict(raised=False, reason='', acts=[], direction=None))
        save_json(root / 'stubs' / f'{sid}.json', wire)
    config = dict(version=1, format='engine_rerun_v1', scorer='draft_11', steps_version=6,
                  dimensions=list(DIMENSIONS), sessions=SESSIONS[:2], tasks=tasks,
                  ai_failure_context=contexts,
                  packet_ids={s: c['packet_ids'] for s,c in contexts.items()},
                  model=MODEL, backend='litellm', reasoning_effort='high', repeats=1,
                  ai_failure_rule='L356', final_count=2, sha256=pins, dry_run=False,
                  rubric=dict(revision='draft_13', sha256=package.pins['rubric_sha256']))
    save_json(root / SOURCE / 'config.json', config)
    plan = plan_rerun(root, SOURCE, RUBRIC, dimension='discernment')
    return plan, saved_answer_stubs(plan, root / 'stubs')
