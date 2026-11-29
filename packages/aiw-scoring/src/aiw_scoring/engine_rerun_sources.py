"""Plan disjoint saved runs as one rerun, without staging or rewriting their inputs."""

import copy
import json
from dataclasses import replace
from pathlib import Path

from aiw_scoring.engine_rerun import RerunRefusal, plan_rerun, select_sessions
from aiw_scoring.hashes import digest
from aiw_scoring.saved_inputs import safe_path


def plan_sources(root, source_run, rubric, *, dimension, sessions=None, packets=None,
                 additional=()):
    if additional and dimension != 'discernment':
        raise RerunRefusal('engine_rerun_sources_requires_discernment')
    if not additional:
        return plan_rerun(root, source_run, rubric, dimension=dimension,
                          sessions=sessions, packets=packets)
    configs = [Path(root) / source_run / 'config.json', *additional]
    plans = []
    for path in configs:
        source = json.loads(safe_path(path).read_bytes())
        wanted = (None if sessions is None else
                  [sid for sid in source['sessions'] if sid in sessions])
        if wanted == []:
            continue
        plans.append(plan_rerun(path.parent.parent, path.parent.name, rubric, dimension=dimension,
                                sessions=wanted, packets=packets))
    if not plans:
        raise RerunRefusal('engine_rerun_sessions_invalid')
    return combine(plans, sessions)


def combine(plans, wanted=None):
    first = plans[0]
    sessions = [sid for plan in plans for sid in plan.config['sessions']]
    if len(sessions) != len(set(sessions)):
        raise RerunRefusal('engine_rerun_sources_overlap')
    selected = select_sessions(sessions, wanted)
    if wanted is not None:
        selected = list(wanted)
    config = copy.deepcopy(first.config)
    for plan in plans[1:]:
        if (plan.spec.sha256 != first.spec.sha256 or plan.facts != first.facts
                or any(plan.config[key] != config[key] for key in (
                    'model','backend','reasoning_effort','scorer','dimensions','repeats','final_count'))
                or plan.config['packets_root'] != config['packets_root']):
            raise RerunRefusal('engine_rerun_sources_incompatible')
    config['sessions'] = selected
    for key in ('tasks','packet_ids','ai_failure_context','active_library_items','kept_requests'):
        if key in config:
            config[key] = {sid: value for plan in plans for sid, value in plan.config[key].items()}
    for key in ('packets','discernment_requests'):
        config['sha256'][key] = {sid: value for plan in plans
                                 for sid, value in plan.config['sha256'][key].items()}
    config['source_runs'] = [source for plan in plans for source in plan.config['source_runs']]
    copies = {key: value for plan in plans for key, value in plan.copies.items()}
    config['source'].update(sessions=sum(p.config['source']['sessions'] for p in plans),
                            copied_files=len(copies), copied_sha256=digest(
                                ''.join(f'{k} {v}\n' for k,v in sorted(copies.items())).encode()))
    config['session_selection'] = dict(sessions=len(selected),
                                      sha256=digest('\n'.join(selected).encode()))
    k1 = dict(checked=len(selected), equal=len(selected), mismatch_count=0,
              packets_sha256=digest(''.join(
                  f"{sid} {config['sha256']['packets'][sid]['packet.md']}\n"
                  for sid in selected).encode()),
              requests_sha256=digest(''.join(
                  f"{sid} {config['sha256']['discernment_requests'][sid]}\n"
                  for sid in selected).encode()))
    merged = {key: {k:v for plan in plans for k,v in getattr(plan,key).items()}
              for key in ('messages','tables','copies','copy_paths')}
    return replace(first, config=config, k1=k1, **merged)
