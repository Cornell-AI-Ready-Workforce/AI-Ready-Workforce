"""Text-free scoring context from one rendered packet; timing is an explicit input."""

from aiw_scoring.evidence_context import build_code_facts, chat_marker_acts
from aiw_scoring.packet_quotes import unshared_quote_acts
from aiw_scoring.rating_packet import parse_packet
from aiw_scoring.step_context import ai_failure_context, context_ids
from aiw_scoring.step_prompts_v6 import validate_facts

# validate_facts reads these fields; the code facts read must_not_share.
FACTS_FIELDS = (
    "things_that_matter",
    "material_gaps",
    "sources",
    "person_only_steps",
    "must_not_share",
    "open_choices",
)


def deliverable_labels(records):
    policy = records.sessions[0].get("policy") or {} if records.sessions else {}
    brief = policy.get("cowork_brief") or {}
    return {row["key"]: row["label"] for row in brief.get("deliverables", ())}


def build_context(packet_text: str, facts: dict, *, timing: bool, spec,
                  deliverable_labels=None, records=None) -> dict:
    """Equal to legacy scoring_context(packet_text, facts, 6) plus prepare's packet_ids.

    ``spec`` is the bound rubric; build_code_facts reads its evidence and filter policies.

    With a must_not_share list, the context also holds mns_chat_acts (L521).

    Only the draft 11 timing rules are ported; draft 13 and production use timing=True.
    """
    if type(timing) is not bool:
        raise TypeError("timing must be True or False")
    if not timing:
        raise ValueError("timing_off_not_ported")
    missing = [name for name in FACTS_FIELDS if name not in facts]
    if missing:
        raise ValueError("facts_field_missing: " + ", ".join(missing))
    validate_facts(facts)
    parsed = parse_packet(packet_text)
    context = ai_failure_context(parsed)
    context["code_facts"] = build_code_facts(
        spec, parsed, facts, deliverable_labels=deliverable_labels
    )
    from aiw_scoring.library_triggers import trigger_on

    if trigger_on("must_not_share", facts):
        excluded = unshared_quote_acts(records, parsed, facts) if records is not None else ()
        context["mns_chat_acts"] = chat_marker_acts(
            parsed, facts, spec=spec, excluded_acts=excluded
        )
    finals = parsed.get("final", [])
    context["present_final_ids"] = [
        x["revision_id"]
        for x in finals
        if x.get("revision_id")
        and x.get("body") is not None
        and not x["body"].startswith("MISSING:")
    ]
    context["missing_final_refs"] = [
        x["body"]
        for x in finals
        if isinstance(x.get("body"), str) and x["body"].startswith("MISSING:")
    ] + [x for x in parsed.get("header_notes", []) if x.startswith("MISSING: final deliverables")]
    ids = sorted(context_ids(packet_text))
    context["missing_refs"] = [ref for ref in ids if ref.startswith("MISSING:")]
    context["packet_ids"] = ids
    return context
