"""Discernment trace candidates, row admission and the existing answer-field contract."""

import json

import fastjsonschema

from aiw_scoring import candidates_final
from aiw_scoring.candidate_table import CandidateTable
from aiw_scoring.step_schema import compile_prompt
from aiw_scoring.step_scorer_validation import validate_content

BUILDERS = {'discernment_table': candidates_final.build_table}


def render_block(table: CandidateTable) -> bytes:
    return candidates_final.render_block(table)


def rows_validator(request, wire, schema):
    row_prompt, prompt = compile_prompt(wire, ''), compile_prompt(schema, '')

    def validate(content):
        try:
            answer = json.loads(content)
        except (ValueError, TypeError):
            return None, [dict(field='$', error='invalid_json')]
        try:
            row_prompt['validate'](answer)
        except fastjsonschema.JsonSchemaValueException as exc:
            path = [x if x in row_prompt['fields'] or x.isdigit() else '$' for x in exc.path[1:]]
            field = '.'.join(path) or '$'
            if exc.rule == 'required' and isinstance(exc.value, dict):
                return None, [dict(field=f'{field}.{name}', error='required')
                              for name in exc.rule_definition if name not in exc.value]
            return None, [dict(field=field, error=f'schema:{exc.rule}')]
        errors = candidates_final.row_errors(answer, request.candidates, request.context)
        if errors:
            return None, errors
        fields, provenance = candidates_final.rows_to_fields(
            answer, request.candidates, request.facts, request.context, request.scorer)
        data, errors = validate_content(json.dumps(fields), request.dimension, prompt,
                                        request.facts, request.context, 6, scorer=request.scorer)
        # Legacy citation checks report a leaf name, unlike membership and issue checks.
        # Resolve those unknown ids before applying the row provenance.
        unknown_paths = {}
        allowed = set(request.context.get("packet_ids", request.context["act_positions"]))
        allowed.update(request.context.get("missing_final_refs", []))
        allowed.update(request.context.get("missing_refs", []))
        for path in provenance:
            parts = path.split(".")
            if len(parts) != 3 or parts[-1] not in {"act", "raised_by", "closed_by", "failed_turn"}:
                continue
            value = fields[parts[0]][int(parts[1])][parts[2]]
            if value is not None and value not in allowed and value not in {"open", "unknown"}:
                unknown_paths.setdefault(parts[-1], []).append(path)
        mapped = []
        for error in errors:
            field = error['field']
            if error['error'] == 'unknown_packet_id' and unknown_paths.get(field):
                field = unknown_paths[field].pop(0)
            prefix = next((key for key in sorted(provenance, key=len, reverse=True)
                           if field == key or field.startswith(key + '.')), None)
            if prefix is not None:
                field = provenance[prefix] + field[len(prefix):]
            mapped.append(dict(error, field=field))
        if not mapped:
            # Keep fact rows intact; L670 hand credit is separate from fact membership.
            data['dis_hand_edits'] = candidates_final.hand_edits(answer, request.candidates)
        return (None, mapped) if mapped else (data, [])

    return validate
