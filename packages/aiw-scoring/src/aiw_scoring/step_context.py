"""Text-free scoring context from the packet's recorded event metadata."""

import re

from aiw_scoring.rating_packet import blocks, first_ai_output, parse_packet

MISSING_MARKER = re.compile(
    r"\bMISSING: (?:"
    r"document [\w-]+"
    r"|revision [\w-]+ (?:"
    r"is not earlier in the trace|is not in artifact_revisions|content was purged)"
    r"|parent [\w-]+ content; diff from empty"
    r"|message [\w-]+ body"
    r"|context item [\w-]+ (?:is not in workspace_context_items|quote was purged)$"
    r"|changeset [\w-]+$"
    r"|brief (?:objective|title)"
    r"|request email sources/.+$"
    r"|session_submitted event$"
    r"|submission source .+$"
    r"|trace event for revision [\w-]+$"
    r"|final deliverables in the submission event$"
    r"|final revision [\w-]+ is not in the trace"
    r"|session record"
    r"|event log$"
    r"|session_started event; times count from the first event$"
    r")"
)


def ai_failure_context(packet: str | dict) -> dict:
    """Use parsed trace entries; chat and person revisions are not AI output."""
    packet = parse_packet(packet) if isinstance(packet, str) else packet
    trace = packet["trace"]
    failed = {entry["id"]: entry["answers"] for entry in trace if entry["kind"] == "ai_no_reply"}
    output = first_ai_output(trace) is not None
    return {
        "case": (2 if output else 1) if failed else None,
        "failed_turns": failed,
        "act_positions": {
            **{entry["id"]: -1 for entry in packet.get("starting", [])},
            **{entry["id"]: i for i, entry in enumerate(trace)},
        },
        "act_kinds": {
            **{entry["id"]: "starting" for entry in packet.get("starting", [])},
            **{entry["id"]: entry["kind"] for entry in trace},
        },
    }


def _document(entry):
    if entry["kind"] in ("person_message", "person_answer"):
        return entry.get("open_document")
    if entry["kind"] in ("person_edit", "person_restore", "ai_revision"):
        return entry.get("title")
    if entry["kind"] in ("opened", "viewed"):
        title = re.sub(r"^Person (?:opened|viewed) ", "", entry["label"])
        title = re.split(r", showing |, MISSING:", title)[0]
        return re.sub(r" \([^)]*\)$", "", title) if entry["kind"] == "viewed" else title
    return None


def scoring_context(packet, facts, steps_version=6):
    """The steps version 6 context of a packet; other versions are refused."""
    if steps_version != 6:
        raise ValueError("unsupported steps version")
    from aiw_scoring.step_context_v6 import packet_code_facts_v6

    parsed = parse_packet(packet) if isinstance(packet, str) else packet
    context = ai_failure_context(parsed)
    # Legacy steps version 6 contexts ran the draft_11 rules, which add file timing.
    context["code_facts"] = packet_code_facts_v6(parsed, facts, timing=True)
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
    ]
    context["missing_final_refs"] += [
        x for x in parsed.get("header_notes", []) if x.startswith("MISSING: final deliverables")
    ]
    context["missing_refs"] = (
        sorted(ref for ref in context_ids(packet) if ref.startswith("MISSING:"))
        if isinstance(packet, str)
        else []
    )
    return context


def context_ids(packet):
    """Packet citations without copying document or message bodies into context."""
    from aiw_scoring.rating_packet import ENTRY

    result = set()
    for block in blocks(packet):
        if block["type"] != "line":
            if block["text"] == "MISSING: brief objective":
                result.add(block["text"])
            continue
        match = ENTRY.match(block["text"])
        if match and match[1] != "?":
            result.add(match[1])
        result.update(MISSING_MARKER.findall(block["text"]))
    return result
