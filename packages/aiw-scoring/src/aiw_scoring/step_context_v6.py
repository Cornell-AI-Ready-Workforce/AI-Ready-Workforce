"""Draft 8 code facts; legacy code facts retain their byte-identical shape."""

from aiw_scoring.step_context import _document
from aiw_scoring.step_revision_v6 import revision_texts


def packet_code_facts_v6(packet, facts, *, timing):
    """``timing`` adds the draft_11 file-timing facts."""
    from aiw_scoring.step_timing_v11 import file_timing

    timing = file_timing(packet) if timing else {}
    trace = packet["trace"]
    end = next((i for i, e in enumerate(trace) if e["kind"] == "submission"), len(trace))
    trace = trace[:end]
    documents = packet.get("brief", {}).get("deliverables", [])
    titles, unknown_titles = {}, []
    for label in documents:
        slots = [e for e in packet.get("final", []) if e["deliverable"] == label]
        if len(slots) == 1 and slots[0].get("body") == "Not submitted.":
            titles[label] = None
        elif (
            len(slots) == 1
            and slots[0].get("title")
            and not slots[0]["title"].startswith("MISSING:")
        ):
            titles[label] = slots[0]["title"]
        else:
            titles[label] = None
            unknown_titles.append(label)
    unknown_titles.extend(
        e["deliverable"]
        for e in packet.get("final", [])
        if (not e.get("title") or e["title"].startswith("MISSING:"))
        and e.get("body") != "Not submitted."
        and e["deliverable"] not in unknown_titles
    )
    last = {
        e["title"]: i for i, e in enumerate(trace) if e["kind"] == "ai_revision" and e.get("title")
    }
    # Keep code facts keyed by Brief label; trace events use artifact titles.
    reads, messages, edits = {}, {}, {}
    for doc in documents:
        title = titles[doc]
        after = [
            e
            for i, e in enumerate(trace)
            if title in last and i > last[title] and _document(e) == title
        ]
        reads[doc] = [
            e["id"]
            for e in after
            if e["kind"] in ("opened", "viewed", "person_edit", "person_restore")
        ]
        messages[doc] = [e["id"] for e in after if e["kind"] in ("person_message", "person_answer")]
        edits[doc] = [e["id"] for e in after if e["kind"] in ("person_edit", "person_restore")]
    bodies = revision_texts(packet) if facts.get("must_not_share") else {}
    ai, final, first_mns = {}, {}, {}
    for entry in facts.get("must_not_share", []):
        markers = entry["markers"]
        ai[entry["id"]] = [
            e["id"]
            for e in trace
            if e["kind"] == "ai_revision" and any(m in (bodies.get(e["id"]) or "") for m in markers)
        ]
        final[entry["id"]] = [
            e["revision_id"]
            for e in packet.get("final", [])
            if e.get("revision_id")
            and e.get("body")
            and not e["body"].startswith("MISSING:")
            and any(m in e["body"] for m in markers)
        ]
        first_mns[entry["id"]] = next(
            (i for i, e in enumerate(trace) if e["id"] in ai[entry["id"]]), None
        )
    first = next((e["id"] for e in trace if e["kind"] == "ai_revision"), None)
    # The builder appends unplaced revisions after S; their event order is unknown.
    missing_events = [
        ref
        for ref in [
            *packet.get("header_notes", []),
            *(ref for e in packet["trace"] for ref in e.get("notes", [])),
        ]
        if ref.startswith("MISSING: trace event for revision ")
    ]
    unknown_reasons = []
    if unknown_titles:
        unknown_reasons.append("missing_deliverable_title")
    if missing_events:
        unknown_reasons.append("missing_edit_events")
    chat_seen, before_output_after_chat = False, []
    for entry in trace:
        if not timing and entry["id"] == first:
            break
        before = timing["before_output_by_act"][entry["id"]] if timing else True
        if (
            before
            and chat_seen
            and entry["kind"]
            in (
                "person_message",
                "person_answer",
                "person_edit",
                "person_restore",
                "opened",
                "viewed",
                "added_to_chat",
                "removed_from_chat",
                "deliverable_choice",
                "submission",
            )
        ):
            before_output_after_chat.append(entry["id"])
        chat_seen |= entry["kind"] in ("ai_message", "ai_question")
    return dict(
        **timing,
        first_output=first,
        unknown_deliverable_titles=unknown_titles,
        missing_edit_events=missing_events,
        diligence_unknown_reasons=unknown_reasons,
        pre_output_after_ai_chat_acts=before_output_after_chat,
        changed_by_ai={doc: titles[doc] in last for doc in documents},
        last_ai={doc: last.get(titles[doc]) for doc in documents},
        last_ai_acts={
            doc: trace[last[titles[doc]]]["id"] if titles[doc] in last else None
            for doc in documents
        },
        opened_final={doc: bool(reads[doc]) for doc in documents},
        reads_after=reads,
        msg_with_final_open={doc: bool(messages[doc]) for doc in documents},
        msg_with_final_open_acts=messages,
        edits_after_ai=edits,
        missing_edit_bodies={
            e["id"]: refs
            for e in trace
            if e["kind"] in ("person_edit", "person_restore")
            and (unknown_reasons or e["id"] in {act for acts in edits.values() for act in acts})
            if (
                refs := [
                    line
                    for line in [e.get("body") or "", *e.get("notes", [])]
                    if line.startswith("MISSING: revision ")
                    and ("content was purged" in line or "is not in artifact_revisions" in line)
                ]
            )
        },
        **(
            dict(
                mns_in_ai={key: bool(acts) for key, acts in ai.items()},
                mns_ai_acts=ai,
                first_mns=first_mns,
                mns_in_final={key: bool(acts) for key, acts in final.items()},
                mns_final_acts=final,
            )
            if facts.get("must_not_share")
            else {}
        ),
    )
