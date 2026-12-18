"""Discernment trace candidates, row admission and the existing answer-field contract."""

from aiw_scoring import candidates_final
from aiw_scoring.candidate_table import CandidateTable
from aiw_scoring.step_schema import compile_prompt
from aiw_scoring.step_scorer_validation import parse_content

BUILDERS = {'discernment_table': candidates_final.build_table}


def render_block(table: CandidateTable) -> bytes:
    return candidates_final.render_block(table)


def rows_validator(request, wire, check_fields):
    row_prompt = compile_prompt(wire, '')

    def validate(content):
        answer, errors = parse_content(content, row_prompt)
        if errors:
            return None, errors
        errors = candidates_final.row_errors(answer, request.candidates, request.context)
        if errors:
            return None, errors
        fields, provenance = candidates_final.rows_to_fields(
            answer, request.candidates, request.facts, request.context, request.scorer)
        # Row identity and attribution are checked before admitting derived fields.
        edits = candidates_final.hand_edits(answer, request.candidates)
        data, errors = check_fields(fields, edits)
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
        return (None, mapped) if mapped else (data, [])

    return validate
