"""Resolve artifact identities and evaluate rubric timing filters on parsed events."""

import re


def document_identity(entry):
    """Use recorded artifact titles and labels; messages carry their open artifact."""
    if entry["kind"] in ("person_message", "person_answer"):
        return entry.get("open_document")
    if entry["kind"] in ("person_edit", "person_restore", "ai_revision"):
        return entry.get("title")
    if entry["kind"] in ("opened", "viewed"):
        title = re.sub(r"^Person (?:opened|viewed) ", "", entry["label"])
        title = re.split(r", showing |, MISSING:", title)[0]
        return re.sub(r" \([^)]*\)$", "", title) if entry["kind"] == "viewed" else title
    return None


def _timed(policy, index, targets, cuts, submission):
    if policy["boundary"] != "first_ai_revision_per_file":
        raise ValueError("evidence_timing_boundary")
    selected = targets or (cuts if policy["fallback"] == "all_known_files" else ())
    values = [
        index < cuts[file] if policy["side"] == "before" else index >= cuts[file]
        for file in selected
    ]
    result = any(values) if policy["aggregation"] == "any_target" else bool(values) and all(values)
    return result and (not policy["before_submission"] or index < submission)


def file_timing(spec, packet):
    """Evaluate before/after independently across named targets or the declared fallback."""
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
            title = document_identity(entry)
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
        before[entry["id"]] = _timed(spec.policies["filters"]["before_file"], i, targets, cuts, end)
        after[entry["id"]] = _timed(spec.policies["filters"]["after_file"], i, targets, cuts, end)
    return dict(first_output_by_file=files, before_output_by_act=before, after_output_by_act=after)
