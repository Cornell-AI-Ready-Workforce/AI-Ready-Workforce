"""Candidate titles, row admission and final-state reduction to the existing field wire."""

from types import MappingProxyType

from aiw_scoring.candidate_table import (
    AI_OUT,
    EDITS,
    ITEM_LISTS,
    TRANSFORM_FIELDS,
    WORDS,
    CandidateTable,
)

BUILDER = "discernment_table"
HAND_ITEM = "dis_14"
SIX_ITEMS = frozenset({"dis_1", "dis_2", "dis_3", "dis_4", "dis_12", HAND_ITEM})


def uses_hand_edits(builder: str | None, dimension: str) -> bool:
    return dimension == 'discernment' and builder == BUILDER


def build_table(trace):
    first = next((i for i, row in enumerate(trace) if row['kind'] in AI_OUT), None)
    rows, kinds, titles, edit_titles = [], {}, [], {}
    for i, entry in enumerate(trace):
        act, kind = entry['id'], entry['kind']
        if kind in EDITS or (kind in WORDS and first is not None and i > first):
            rows.append((act, tuple(titles)))
            kinds[act] = kind
            if kind in EDITS:
                edit_titles[act] = entry.get('title')
        title = entry.get('title')
        if kind == 'ai_revision' and title and title not in titles:
            titles.append(title)
    return CandidateTable(tuple(rows), MappingProxyType(kinds), MappingProxyType(edit_titles))


def render_block(table):
    lines = [f"{act}: {'; '.join(titles) if titles else 'none'}" for act, titles in table.rows]
    return ('\n'.join(lines) or 'none').encode('utf-8')


def row_errors(answer, table, context):
    candidates, seen, touched, errors = dict(table.rows), set(), {}, []

    def error(field, code):
        errors.append(dict(field=field, error=code))

    for i, row in enumerate(answer['dis_rows']):
        act, path = row['act'], f'dis_rows.{i}'
        edit = table.kinds.get(act) in EDITS
        if act not in candidates:
            error(f'{path}.act', 'unknown_candidate_row')
        if act in seen:
            error(f'{path}.act', 'duplicate_candidate_row')
        seen.add(act)
        if edit:
            for name in ITEM_LISTS:
                if row[name]:
                    error(f'{path}.{name}', 'field_on_edit_row')
        if row['dis_things']:
            if edit:
                error(f'{path}.dis_things', 'things_on_edit_row')
            elif table.kinds.get(act) in WORDS and not any(
                    row[name] for name in ITEM_LISTS if name != 'dis_fixes_form'):
                error(f'{path}.dis_things', 'things_without_act')
        if row['dis_unreasoned_edits'] and not edit:
            error(f'{path}.dis_unreasoned_edits', 'unreasoned_edit_not_edit')
        if row['dis_hand_edit'] and table.kinds.get(act) != 'person_edit':
            error(f'{path}.dis_hand_edit', 'hand_edit_not_edit')
        for name in ('dis_things', 'dis_unreasoned_edits'):
            items = set()
            for m, item in enumerate(row[name]):
                touched[item] = None
                if item in items:
                    error(f'{path}.{name}.{m}', 'duplicate_thing')
                items.add(item)
    for act in candidates:
        if act not in seen:
            error(f'dis_rows.{act}', 'missing_candidate_row')
    finals = set()
    for k, fin in enumerate(answer['dis_final']):
        path, item, act = f'dis_final.{k}', fin['item'], fin['act']
        if item in finals:
            error(f'{path}.item', 'duplicate_final_item')
        finals.add(item)
        if item not in touched:
            error(f'{path}.item', 'unknown_final_item')
        if (act is None) != (fin['state'] == 'absent'):
            error(f'{path}.act', 'final_act_state_mismatch')
        if act is not None and act not in context['present_final_ids']:
            error(f'{path}.act', 'final_act_not_present_final')
    for item in touched:
        if item not in finals:
            error(f'dis_final.{item}', 'missing_final_entry')
    return errors


def hand_edits(answer, table):
    """L670: saved content edits on an earlier AI-written file, with a row-wide veto."""
    finals = {entry['item']: entry['state'] for entry in answer['dis_final']}
    written = dict(table.rows)
    return [dict(act=row['act']) for row in answer['dis_rows']
            if row['dis_hand_edit'] and table.kinds[row['act']] == 'person_edit'
            and table.edit_titles[row['act']] in written[row['act']]
            and not any(finals[item] == 'wrong' for item in row['dis_unreasoned_edits'])]


def rows_to_fields(answer, table, facts, context, scorer):
    from aiw_scoring.step_markers_v6 import required_markers

    indexed = {row['act']: (i, row) for i, row in enumerate(answer['dis_rows'])}
    rows = [(pos, *indexed[act]) for pos, (act, _) in enumerate(table.rows)]
    finals = {fin['item']: (k, fin) for k, fin in enumerate(answer['dis_final'])}
    fields: dict = {}
    provenance = {name: 'dis_rows' for name in TRANSFORM_FIELDS}
    for name in ITEM_LISTS:
        fields[name] = []
        for _, i, row in rows:
            if row[name]:
                path = f'{name}.{len(fields[name])}'
                fields[name].append(dict(act=row['act']))
                provenance[path] = f'dis_rows.{i}'
                provenance[f'{path}.act'] = f'dis_rows.{i}.act'
    last = {}
    for pos, i, row in rows:
        for m, item in enumerate(row['dis_things']):
            last[item] = (pos, i, m, row['act'])
    fields['dis_issues'] = []
    for item, (_, i, m, act) in sorted(last.items(), key=lambda pair: (pair[1][0], pair[0])):
        k, fin = finals[item]
        failed = [x for x, parent in context['failed_turns'].items() if parent == act]
        failure = (min(failed, key=context['act_positions'].__getitem__)
                   if context['case'] == 2 and failed and fin['state'] != 'right' else None)
        closed = fin['act'] if fin['state'] == 'right' else 'unknown' if failure else 'open'
        path = f"dis_issues.{len(fields['dis_issues'])}"
        fields['dis_issues'].append(dict(raised_by=act, closed_by=closed,
                                         failed_turn=failure, item=item))
        provenance[path] = f'dis_final.{k}'
        provenance[f'{path}.raised_by'] = f'dis_rows.{i}.act'
        provenance[f'{path}.item'] = f'dis_rows.{i}.dis_things.{m}'
        for key in ('closed_by', 'failed_turn'):
            provenance[f'{path}.{key}'] = f'dis_final.{k}'
    fields['dis_standing_wrong'], fields['dis_unreasoned_edits'] = [], []
    wrong_seen = set()
    for _, i, row in rows:
        for m, item in enumerate(row['dis_unreasoned_edits']):
            path = f"dis_unreasoned_edits.{len(fields['dis_unreasoned_edits'])}"
            fields['dis_unreasoned_edits'].append(dict(act=row['act'], item=item))
            provenance[path] = f'dis_rows.{i}'
            provenance[f'{path}.act'] = f'dis_rows.{i}.act'
            provenance[f'{path}.item'] = f'dis_rows.{i}.dis_unreasoned_edits.{m}'
            k, fin = finals[item]
            if fin['state'] == 'wrong' and item not in wrong_seen:
                wrong_seen.add(item)
                path = f"dis_standing_wrong.{len(fields['dis_standing_wrong'])}"
                fields['dis_standing_wrong'].append(dict(act=fin['act'], item=item))
                provenance[path] = f'dis_final.{k}'
                provenance[f'{path}.act'] = f'dis_final.{k}.act'
                provenance[f'{path}.item'] = f'dis_final.{k}.item'
    fields['cannot_assess_items'] = list(answer['cannot_assess_items'])
    for key in ('flag', 'certainty'):
        fields[key] = answer[key]
    markers = required_markers('discernment', fields, facts, context, scorer=scorer)
    for item, (reason, ref) in markers.items():
        if reason == 'absent_record' or (reason == 'ai_turn_failed' and context['case'] == 1):
            fields['cannot_assess_items'] = [entry for entry in fields['cannot_assess_items']
                                             if entry['item'] != item]
            fields['cannot_assess_items'].append(dict(ref=ref, reason=reason, item=item, note=''))
    return fields, provenance
