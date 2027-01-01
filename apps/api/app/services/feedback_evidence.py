"""Evidence that can support a source contradiction or a gap in submitted work."""


def source_bodies(bundle):
    return {row["source_id"]: row["text"] for row in bundle["sources"]
            if row["text"] not in {row["title"], row.get("plain_title")}}


def gap_references(refs, bundle):
    """A gap needs a requirement. Only a submitted file can show the wrong text.

    Keep earlier drafts and AI replies available for other questions. Remove
    invalid gap citations before passing any diagnosis to repair.
    """
    requirements = source_bodies(bundle)
    requirements.update({row["message_id"]: row.get("body") or "" for row in bundle["messages"]
                         if row["role"] == "candidate"})
    finals = {row[key]: row["text"] for row in bundle["final_files"] for key in ("slot_id", "revision_id")}
    valid = []
    has_requirement = False
    for ref in refs:
        if ref["claim_field"] == "gap_exists":
            key, span = ref["source_id"], ref["exact_span"]
            if not span.strip():
                continue
            if span in requirements.get(key, ""):
                has_requirement = True
            elif span not in finals.get(key, ""):
                continue
        valid.append(ref)
    return valid, bool(finals) and has_requirement
