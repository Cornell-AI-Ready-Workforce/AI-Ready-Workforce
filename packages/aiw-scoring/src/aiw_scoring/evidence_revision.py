"""Reconstruct in-memory revision evidence without reading participant files."""

import re

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def revision_texts(packet):
    current = {e["title"]: e.get("body") for e in packet.get("starting", [])}
    result = {}
    for entry in packet["trace"]:
        if entry["kind"] not in ("ai_revision", "person_edit", "person_restore"):
            continue
        title, body = entry.get("title"), entry.get("body")
        notes = entry.get("notes", [])
        if entry.get("body_kind") == "diff":
            base = (
                "" if any(n.startswith("MISSING: parent ") for n in notes) else current.get(title)
            )
            body = apply_diff(base, body or "")
        elif body is None and "No text change." in notes:
            body = current.get(title)
        if body is not None and body.startswith("MISSING:"):
            body = None
        current[title] = body
        result[entry["id"]] = body
    return result


def apply_diff(base, delta):
    """Reconstruct intact histories; on a missing base retain only the visible new text."""
    lines = delta.splitlines()
    visible = "\n".join(line[1:] for line in lines if line.startswith(("+", " ")))
    if base is None:
        return visible
    old, out, cursor = base.splitlines(), [], 0
    remaining = 0
    for line in lines:
        if match := HUNK.match(line):
            # A zero-count old range names the line before the insertion (G9, L478):
            # "@@ -1,0 +2 @@" inserts after old line 1. Legacy step_revision_v6 inserts before it.
            start = int(match[1]) - (int(match[1]) > 0 and match[2] != "0")
            if start < cursor or start > len(old):
                return visible
            out.extend(old[cursor:start])
            cursor, remaining = start, int(match[2] or 1)
        elif line.startswith("+"):
            out.append(line[1:])
        elif line.startswith(("-", " ")):
            # Deck diffs can insert a slide heading outside the hunk's old-line count.
            if not remaining or cursor >= len(old) or old[cursor] != line[1:]:
                if line.startswith(" "):
                    continue
                return visible
            if line.startswith(" "):
                out.append(line[1:])
            cursor += 1
            remaining -= 1
    out.extend(old[cursor:])
    return "\n".join(out)
