"""Build rubric-controlled file, edit and protected-content evidence from parsed events."""

from aiw_scoring.evidence_revision import revision_texts
from aiw_scoring.evidence_timing import document_identity, file_timing
from aiw_scoring.library_triggers import trigger_on
from aiw_scoring.protected_content import protected_match, scoped_titles, source_shared


def chat_marker_acts(packet, facts, *, spec=None, excluded_acts=()):
    """Protected-content sharing acts before submission, under one unit's match policy."""
    policy = spec.policies["evidence"]["protected_match"] if spec is not None else "exact_string"
    trace = packet["trace"]
    end = next((i for i, e in enumerate(trace) if e["kind"] == "submission"), len(trace))
    return {
        entry["id"]: [
            e["id"]
            for e in trace[:end]
            if e["id"] not in excluded_acts
            and (
                (e["kind"] in ("person_message", "person_answer", "added_to_chat")
                 and protected_match(e.get("body") or "", entry["markers"], policy))
                or (e["kind"] == "added_to_chat" and source_shared(entry, e, facts))
            )
        ]
        for entry in facts.get("must_not_share", [])
    }


def build_code_facts(spec, packet, facts, *, deliverable_labels=None):
    """Read no files; preserve unknown history and submission boundaries explicitly."""
    policy = spec.policies["evidence"]
    read_policy = spec.policies["filters"]["final_read"]
    if read_policy["boundary"] != "last_ai_revision_per_file":
        raise ValueError("evidence_read_boundary")
    if policy["protected_match"] not in ("exact_string", "normalized_string"):
        raise ValueError("evidence_protected_match")
    read_kinds = set(policy["file_events"])
    if policy["messages_count_as_open"]:
        read_kinds.update(("person_message", "person_answer"))
    edit_kinds = set(spec.policies["filters"]["person_edit"]["allow"])
    timing = file_timing(spec, packet)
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
    # The packet protocol keys final slots by Brief label and events by title.
    reads, messages, edits = {}, {}, {}
    for doc in documents:
        title = titles[doc]
        after = [
            e
            for i, e in enumerate(trace if read_policy["before_submission"] else packet["trace"])
            if title in last
            and (i > last[title] if read_policy["side"] == "after" else i < last[title])
            and document_identity(e) == title
        ]
        # The renderer names the displayed revision by its packet act. An earlier
        # revision of this file cannot show the last AI change. Keep unresolved
        # references under the existing policy and preserve edits and restores.
        older = set()
        if title in last and read_policy["side"] == "after":
            older.update(e["id"] for e in packet.get("starting", ()) if e.get("title") == title)
            older.update(
                e["id"] for e in trace[:last[title]]
                if e["kind"] in ("ai_revision", "person_edit", "person_restore")
                and e.get("title") == title
            )
        reads[doc] = [
            e["id"] for e in after
            if e["kind"] in read_kinds
            and not (
                e["kind"] in ("opened", "viewed")
                and e["label"].rpartition(", showing ")[2] in older
            )
        ]
        messages[doc] = [e["id"] for e in after if e["kind"] in ("person_message", "person_answer")]
        edits[doc] = [e["id"] for e in after if e["kind"] in edit_kinds]
    bodies = revision_texts(packet) if trigger_on("must_not_share", facts) else {}
    ai, final, first_mns = {}, {}, {}
    for entry in facts.get("must_not_share", []):
        markers = entry["markers"]
        scope = scoped_titles(entry, packet, deliverable_labels)
        labels = (
            None if scope is None else {deliverable_labels[key] for key in entry["deliverables"]}
        )
        ai[entry["id"]] = [
            e["id"]
            for e in trace
            if e["kind"] == "ai_revision"
            and (scope is None or e.get("title") in scope)
            and protected_match(bodies.get(e["id"]) or "", markers, policy["protected_match"])
        ]
        final[entry["id"]] = [
            e["revision_id"]
            for e in packet.get("final", [])
            if e.get("revision_id")
            and (labels is None or e["deliverable"] in labels)
            and e.get("body")
            and not e["body"].startswith("MISSING:")
            and protected_match(e["body"], markers, policy["protected_match"])
        ]
        first_mns[entry["id"]] = next(
            (i for i, e in enumerate(trace) if e["id"] in ai[entry["id"]]), None
        )
    first = next((e["id"] for e in trace if e["kind"] == "ai_revision"), None)
    # Unplaced revisions follow submission and cannot establish event order.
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
        before = timing["before_output_by_act"][entry["id"]]
        if before and chat_seen and entry["kind"] in spec.policies["filters"]["person"]["allow"]:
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
            if e["kind"] in edit_kinds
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
            if trigger_on("must_not_share", facts)
            else {}
        ),
    )
