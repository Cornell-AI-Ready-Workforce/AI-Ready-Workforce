"""Rater packet Markdown (packets.py) -> JSON for the rating page (plan §9 Phase 0b).

The packet is the source of truth; this module only restructures it. Entry headers, section
headings and fences are recognised outside fenced blocks only, because deliverable text inside a
fence can hold Markdown headings of its own.
"""

import json
import re
import sys
from pathlib import Path
from typing import Any

FENCE = re.compile(r"^(`{3,})(\w*)\s*$")
HEADER_ROW = re.compile(r"^\| ([^|]+?) \| (.*) \|$")
ENTRY = re.compile(r"^\*\*([MPARFDSXC]\d*|\?)\*\* · (.*)$")
AI_FAILURES = re.compile(r"^AI turns that did not complete: \d+ \((X\d+(?:, X\d+)*)\)\.$")
TURN_REQUEST = re.compile(r"^(?:AI did not reply|Person stopped the AI's reply) to ([MP]\d+) ")
PERSON_STOPS = re.compile(
    r"^Person stops followed by a later AI reply: \d+ \((C\d+(?:, C\d+)*)\)\.$"
)
WAIT = re.compile(r" after (?:(\d+) min(?: (\d+) s)?|(\d+) s)(?=[;)]|$)")
SAVED = re.compile(r"; before (?:that|the stop) it saved (R\d+(?:, R\d+)*)")
LAST_STEP = re.compile(r"; last recorded step: ([^;)]+)")
FINAL = re.compile(r"^### (.+?): (.+?), final revision (.+?) `([0-9a-f-]+)`$")
STARTING = re.compile(r"^(.+?) · starting template · `([0-9a-f-]+)`$")
REVISION = re.compile(r"^(.+?) · version (\S+) · `([0-9a-f-]+)`$")
OPEN_DOC = re.compile(r" \(open document: (.+)\)$")
PICKED = re.compile(r"^Person answer to (\S+)(?:, picked option: (.*))?$")
MISSING = "MISSING:"

KINDS = (
    ("Person message", "person_message"),
    ("Person answer to", "person_answer"),
    ("Platform prompt", "platform_prompt"),
    ("AI message", "ai_message"),
    ("AI question", "ai_question"),
    ("AI change to", "ai_change"),
    ("AI revision", "ai_revision"),
    ("Person edit saved", "person_edit"),
    ("Person restored", "person_restore"),
    ("Revision (", "revision_unplaced"),
    ("Person opened", "opened"),
    ("Person viewed", "viewed"),
    ("Person added", "added_to_chat"),
    ("Person removed", "removed_from_chat"),
    ("Person chose", "deliverable_choice"),
    ("Person cleared", "deliverable_choice"),
)
PERSON_KINDS = frozenset(
    {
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
        "person_stop",
    }
)


def blocks(text: str) -> list[dict[str, Any]]:
    """Lines outside fences as {"type": "line"}; each fenced block as {"type": "fence"}."""
    out: list[dict[str, Any]] = []
    fence: str | None = None
    info = ""
    body: list[str] = []
    for line in text.splitlines():
        if fence is None:
            match = FENCE.match(line)
            if match:
                fence, info, body = match.group(1), match.group(2), []
            else:
                out.append({"type": "line", "text": line})
        elif line == fence:
            out.append({"type": "fence", "info": info or "text", "text": "\n".join(body)})
            fence = None
        else:
            body.append(line)
    if fence is not None:
        raise ValueError("unclosed fence")
    return out


def _kind(label: str, prefix: str) -> str:
    if prefix.startswith("C"):
        return "person_stop"
    if prefix.startswith("X"):
        return "ai_no_reply"
    if prefix == "S":
        return "submission"
    if prefix == "?":
        return "missing"
    for start, kind in KINDS:
        if label.startswith(start):
            return kind
    return "other"


def _entry(prefix: str, rest: str) -> dict[str, Any]:
    parts = rest.split(" · ")
    entry: dict[str, Any] = {"id": prefix, "time": parts[0], "label": " · ".join(parts[1:])}
    label = entry["label"]
    kind = _kind(label, prefix)
    if kind in ("ai_revision", "person_edit", "person_restore", "revision_unplaced"):
        match = REVISION.match(" · ".join(parts[2:]))
        if match:
            entry["label"] = parts[1]
            entry["title"], entry["version"], entry["revision_uuid"] = match.groups()
    if kind == "ai_change":
        entry["label"] = label.removesuffix(" (no note)")
        entry["titles"] = [
            t.strip() for t in entry["label"].removeprefix("AI change to ").split(",")
        ]
    if kind in ("person_message", "person_answer", "platform_prompt"):
        match = OPEN_DOC.search(label)
        if match:
            entry["open_document"] = match.group(1)
            entry["label"] = label[: match.start()]
    if kind == "person_answer":
        match = PICKED.match(entry["label"])
        if match:
            entry["answers"] = match.group(1)
            entry["picked_option"] = match.group(2)
    if kind in {"ai_no_reply", "person_stop"}:
        match = TURN_REQUEST.match(label)
        entry["answers"] = match.group(1) if match else None
        wait = WAIT.search(label)
        entry["wait_seconds"] = (
            int(wait[1] or 0) * 60 + int(wait[2] or wait[3] or 0) if wait else None
        )
        saved = SAVED.search(label)
        entry["saved"] = saved[1].split(", ") if saved else []
        if kind == "ai_no_reply":
            entry["recovered"] = label.endswith("; a later AI turn completed)")
            step = LAST_STEP.search(label)
            entry["last_step"] = step[1] if step else None
    entry["kind"] = kind
    entry["actor"] = (
        "person" if kind in PERSON_KINDS else "platform" if kind == "platform_prompt" else "ai"
    )
    entry["body"] = None
    entry["body_kind"] = None
    entry["options"] = []
    entry["notes"] = []
    return entry


def _attach(entry: dict[str, Any], block: dict[str, Any]) -> None:
    if block["type"] == "fence":
        if entry["body"] is None:
            entry["body"], entry["body_kind"] = block["text"], block["info"]
        else:
            entry["notes"].append(block["text"])
        return
    line = block["text"].strip()
    if not line:
        return
    if line.startswith("- Option: "):
        label, _, description = line[len("- Option: ") :].partition(": ")
        entry["options"].append({"label": label, "description": description})
    else:
        entry["notes"].append(line)


def parse_packet(text: str) -> dict[str, Any]:
    header: dict[str, str] = {}
    brief: dict[str, Any] = {"objective": None, "deliverables": [], "sources": [], "email": None}
    starting: list[dict[str, Any]] = []
    trace: list[dict[str, Any]] = []
    final: list[dict[str, Any]] = []
    legend: list[str] = []
    ai_failures: list[str] = []
    person_stops: list[str] = []
    packet_notes: list[str] = []
    section = "header"
    # packets.SOURCE_LABEL, repeated: this parser imports nothing from the package.
    source_label = "Request email"
    current: dict[str, Any] | None = None
    pending: list[str] = []
    for block in blocks(text):
        line = block["text"] if block["type"] == "line" else None
        if line is not None and line.startswith("## "):
            section = line[3:].strip().lower()
            current = None
            continue
        if section == "header":
            match = line and HEADER_ROW.match(line)
            if match and match.group(1) != "Field":
                header[match.group(1)] = match.group(2).strip("`")
        elif section == "brief":
            if block["type"] == "fence":
                if brief["email"] is not None and brief["email"]["body"] is None:
                    brief["email"]["body"] = block["text"]
                elif brief["objective"] is None:
                    brief["objective"] = block["text"]
            elif line.startswith("Deliverables: "):
                brief["deliverables"] = [d.strip() for d in line[14:].rstrip(".").split(";")]
            elif line.startswith("Sources: "):
                brief["sources"] = [s.strip() for s in line[9:].rstrip(".").split(";")]
            elif line.startswith("### "):
                # The primary source heading; its label is "Request email" or the binding's.
                source_label, _, title = line[4:].partition(": ")
                brief["email"] = {"title": title, "body": None}
            elif line.startswith(MISSING):
                packet_notes.append(line)
        elif section == "starting deliverables":
            match = line and ENTRY.match(line)
            if match:
                title, uuid = STARTING.match(match.group(2)).groups()
                current = {
                    "id": match.group(1),
                    "title": title,
                    "revision_uuid": uuid,
                    "body": None,
                }
                starting.append(current)
            elif current is not None and block["type"] == "fence":
                current["body"] = block["text"]
            elif line is not None and line.startswith(MISSING):
                if current is not None and current["body"] is None:
                    current["body"] = line
                else:
                    packet_notes.append(line)
        elif section == "trace":
            failures = line and AI_FAILURES.match(line)
            if failures and current is None:
                ai_failures = failures.group(1).split(", ")
                continue
            stops = line and PERSON_STOPS.match(line)
            if stops and current is None:
                person_stops = stops.group(1).split(", ")
                continue
            match = line and ENTRY.match(line)
            if match:
                current = _entry(match.group(1), match.group(2))
                current["notes"] = pending
                pending = []
                trace.append(current)
            elif current is None:
                if line is not None and line.startswith(MISSING):
                    packet_notes.append(line)
                elif line is not None and line.strip():
                    legend.append(line.strip())
            elif line is not None and line.startswith(MISSING + " trace event"):
                pending.append(line)
            else:
                _attach(current, block)
        elif section == "final deliverables":
            match = line and FINAL.match(line)
            if match:
                deliverable, title, rid, uuid = match.groups()
                current = {
                    "deliverable": deliverable,
                    "title": title,
                    "revision_id": rid,
                    "revision_uuid": uuid,
                    "body": None,
                }
                final.append(current)
            elif line and line.startswith("### "):
                current = {
                    "deliverable": line[4:],
                    "title": None,
                    "revision_id": None,
                    "revision_uuid": None,
                    "body": None,
                }
                final.append(current)
            elif current is not None and line == "Not submitted.":
                current["body"] = line
            elif current is not None and block["type"] == "fence":
                current["body"] = block["text"]
            elif line and line.startswith(MISSING):
                if current is not None and current["body"] is None:
                    current["body"] = line
                else:
                    packet_notes.append(line)
    order = [d.strip().lower() for d in header.get("Dimension order", "").split(",") if d.strip()]
    counts: dict[str, int] = {}
    for entry in trace:
        counts[entry["kind"]] = counts.get(entry["kind"], 0) + 1
    return {
        "session_id": header.get("Session"),
        "task": int(header["Task"]) if header.get("Task", "").isdigit() else None,
        "task_brief": header.get("Task brief"),
        "request_email": header.get(source_label),
        "dimension_order": order,
        "facts_sheet": header.get("Facts sheet"),
        "header_notes": [v for k, v in header.items() if v.startswith(MISSING)] + packet_notes,
        "brief": brief,
        "starting": starting,
        "legend": " ".join(legend),
        "ai_failures": ai_failures,
        "person_stops": person_stops,
        "trace": trace,
        "final": final,
        "counts": counts,
        "words": len(text.split()),
    }


def first_ai_output(trace: list[dict[str, Any]]) -> str | None:
    """First AI revision of any document, including one-tap and undelivered work."""
    return next((entry["id"] for entry in trace if entry["kind"] == "ai_revision"), None)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: rating_packet.py <packet.md> <out.json>", file=sys.stderr)
        return 2
    data = parse_packet(Path(argv[1]).read_text(encoding="utf-8"))
    Path(argv[2]).write_text(
        json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(
        f"{argv[2]}: {len(data['trace'])} entries, {data['words']} words, "
        f"order {data['dimension_order']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
