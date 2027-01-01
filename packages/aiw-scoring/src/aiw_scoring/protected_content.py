"""One protected-content match policy for sharing, leaks and AI applicability."""

import re

DASHES = "-\u2010\u2011\u2013\u2014\u2212"
TRANSLATION = str.maketrans({**dict.fromkeys(DASHES, "-"), "\u2018": "'", "\u2019": "'",
                           "\u201c": '"', "\u201d": '"'})


def protected_match(text, markers, policy="exact_string"):
    if policy == "exact_string":
        return any(marker in text for marker in markers)
    if policy != "normalized_string":
        raise ValueError("evidence_protected_match")

    def normalize(value):
        return re.sub(r"\s+", " ", value.translate(TRANSLATION).casefold()).strip()

    normalized = normalize(text)
    for marker in markers:
        needle = normalize(marker)
        if not needle:
            continue
        start = normalized.find(needle)
        while start >= 0:
            end = start + len(needle)
            if needle[-1].isdigit() and normalized[end:end + 2] in ("st", "nd", "rd", "th"):
                end += 2
            edges = normalized[start - 1:start] if start else ""
            edges += normalized[end:end + 1]
            if not any(char.isalpha() or char.isdigit() for char in edges):
                return True
            start = normalized.find(needle, start + 1)
    return False


def feedback_protection(facts, *, rubric) -> dict:
    """Bind the local text check to this task. Keep its markers out of reader inputs."""
    return {
        "markers": tuple(
            marker for row in facts.get("must_not_share", ()) for marker in row.get("markers", ())
        ),
        "policy": rubric.policies["evidence"]["protected_match"],
    }


def source_title(title: str) -> str:
    """The title that matches a workspace source file to a facts source: no ``sources/``."""
    return title.removeprefix("sources/")


def protected_source_titles(facts):
    ids = {source_id for entry in facts.get("must_not_share", ())
           for source_id in entry.get("source_ids", ())}
    return {source_title(source["title"]) for source in facts.get("sources", ())
            if source["id"] in ids}


def feedback_sources(sources: list[dict], facts: dict) -> list[dict]:
    """Mark whole files that the task forbids sending to AI. Do not expose matching rules."""
    protected = protected_source_titles(facts)
    return [
        {**row, "must_not_share_with_ai": True} if row["title"] in protected else row
        for row in sources
    ]


def source_shared(entry, act, facts):
    ids = set(entry.get("source_ids", ()))
    label = act.get("label", "")
    if not label.startswith("Person added ") or not label.endswith(" to the chat"):
        return False
    title = source_title(label[len("Person added "):-len(" to the chat")])
    return any(
        source["id"] in ids
        and source_title(source["title"]) == title
        for source in facts.get("sources", ())
    )


def scoped_titles(entry, packet, deliverable_labels):
    if "deliverables" not in entry:
        return None
    if deliverable_labels is None:
        raise ValueError("protected_deliverable_labels_missing")
    if not set(entry["deliverables"]) <= deliverable_labels.keys():
        raise ValueError("protected_deliverable_unknown")
    labels = {deliverable_labels[key] for key in entry["deliverables"]}
    return {row["title"] for row in packet.get("final", ())
            if row["deliverable"] in labels and row.get("title")}
