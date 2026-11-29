"""L436 file identities and independent before/after timing for scorer and calibration."""

import re

from aiw_scoring.step_context import _document


def file_timing(packet):
    """Test before_any and after_any over named targets, or all files when unnamed."""
    trace = packet["trace"]
    end = next((i for i, entry in enumerate(trace) if entry["kind"] == "submission"), len(trace))
    aliases, files = {}, {}

    def add(name, target=None):
        if not name or name.startswith("MISSING:"):
            return
        target = target or name
        canonical = aliases.get(target.casefold(), target)
        aliases[name.casefold()] = canonical
        aliases[target.casefold()] = canonical
        files.setdefault(canonical, None)

    for entry in packet.get("final", []):
        title = entry.get("title")
        if title and not title.startswith("MISSING:"):
            add(title)
            add(entry["deliverable"], title)
    for entry in packet.get("starting", []):
        add(entry.get("title"))
    for entry in trace[:end]:
        if entry["kind"] == "ai_revision":
            add(entry.get("title"))
    if not files:
        add("(unnamed file)")

    positions = {entry["id"]: i for i, entry in enumerate(trace)}
    for entry in trace[:end]:
        if entry["kind"] != "ai_revision":
            continue
        title = entry.get("title")
        if not title or title.startswith("MISSING:"):
            if len(files) != 1:
                raise ValueError("draft11_output_file_missing")
            file = next(iter(files))
        else:
            file = aliases[title.casefold()]
        if files[file] is None:
            files[file] = entry["id"]
    cuts = {
        file: positions[act] if act is not None else float("inf") for file, act in files.items()
    }
    matches = {
        name: re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.IGNORECASE)
        for name in aliases
    }
    before = {entry["id"]: True for entry in packet.get("starting", [])}
    after = {entry["id"]: False for entry in packet.get("starting", [])}
    for i, entry in enumerate(trace):
        if entry["kind"] in ("person_message", "person_answer"):
            text = "\n".join(filter(None, (entry.get("body"), entry.get("picked_option"))))
            targets = {aliases[name] for name, pattern in matches.items() if pattern.search(text)}
        else:
            title = _document(entry)
            label = re.split(r", showing |, MISSING:", entry["label"])[0]
            if entry["kind"] == "added_to_chat":
                match = re.fullmatch(r"Person added (.+) to the chat", label)
                title = match[1] if match else title
            elif entry["kind"] == "deliverable_choice":
                match = re.fullmatch(r"Person chose (.+) as the .+|Person cleared the (.+)", label)
                title = next((name for name in match.groups() if name), title) if match else title
            targets = (
                {aliases[title.casefold()]} if title and title.casefold() in aliases else set()
            )
        target_cuts = [cuts[file] for file in targets or files]
        before[entry["id"]] = any(i < cut for cut in target_cuts)
        after[entry["id"]] = any(i >= cut for cut in target_cuts)
    return dict(first_output_by_file=files, before_output_by_act=before, after_output_by_act=after)
