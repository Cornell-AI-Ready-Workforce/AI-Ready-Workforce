"""Generate catalogue pages from authenticated entries and copied judge bytes."""

import json

from aiw_scoring.library import canonical, entry_pieces, entry_properties
from aiw_scoring.rubric import RubricError


def _cell(value) -> str:
    raw = value if isinstance(value, str) else canonical(value).decode("ascii")
    return raw.replace("|", "\\|").replace("\n", "<br>")


def catalogue(entries, snapshot, spec) -> dict[str, bytes]:
    ordered = [entries[key] for key in snapshot["entry_order"]]
    index = ["# Rubric library", "", "| Id | Name | Dimension | Kind | Status | Trigger | Tier |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    result = {}
    fixed = snapshot.get("fixed_dimensions", ())
    for dimension in fixed:
        from aiw_scoring.library_assembly import schemas

        entry = next(row for row in ordered if row["dimension"] == dimension)
        judge = b"".join(raw for _, _, raw in entry_pieces(entry, snapshot, spec)).decode("utf-8")
        wire = schemas(spec, {"must_not_share": [{}]}, rows=True)[dimension]
        lines = [f"# {dimension.capitalize()}", "", "## Judge text", "", "````text", judge,
                 "````", "", "## Answer schema", "", "````json",
                 json.dumps(wire, ensure_ascii=False, indent=1), "````", ""]
        result.update(shared_pages(f"{dimension}.md", "\n".join(lines).encode("utf-8")))
    for entry in ordered:
        index.append("| " + " | ".join(_cell(value) for value in (
            entry["id"], entry["name"], entry["dimension"], entry["kind"],
            entry["status"], entry["trigger"], entry["tier"],
        )) + " |")
        lines = [f"# {entry['id']}: {entry['name']}", "", "## Fields", "",
                 "| Field | Value |", "| --- | --- |"]
        lines += [f"| {key} | {_cell(value)} |" for key, value in entry.items()
                  if key not in {"name", "question", "phrase", "scenarios", "locks"}]
        if entry["dimension"] in fixed:
            lines += [f"| {key} | {_cell(entry[key])} |" for key in ("scenarios", "locks")]
            lines += ["", f"[Judge text / Answer schema]({entry['dimension']}.md)", "",
                      "## Card wording", "", "| Field | Value |", "| --- | --- |",
                      f"| question | {_cell(entry['question'])} |",
                      f"| phrase | {_cell(entry['phrase'])} |", ""]
            result[f"{entry['id']}.md"] = "\n".join(lines).encode("utf-8")
            continue
        # The separators are Markdown only; every byte inside this block is copied.
        judge = b"".join(raw for _, _, raw in entry_pieces(entry, snapshot, spec)).decode("utf-8")
        lines += ["", "## Judge text", "", "````text", judge, "````", "",
                  "## Answer schema", "", "````json",
                  json.dumps(entry_properties(entry, spec), ensure_ascii=False, indent=1),
                  "````", "", "## Card wording", "", "| Field | Value |", "| --- | --- |",
                  f"| question | {_cell(entry['question'])} |",
                  f"| phrase | {_cell(entry['phrase'])} |", "", "## Used by", ""]
        lines += [f"- {scenario}" for scenario in entry["scenarios"]]
        lines += ["", "## Locks", ""] + [f"- {lock}" for lock in entry["locks"]]
        result[f"{entry['id']}.md"] = ("\n".join(lines).rstrip() + "\n").encode("utf-8")
    result["index.md"] = ("\n".join(index) + "\n").encode("utf-8")
    if snapshot["id"] == "s4":
        from aiw_scoring.rubric_candidates import description_without_discernment

        variant = description_without_discernment(spec.base)
        schema = json.loads(variant.templates["description_wire"])
        lines = ["# Description without Discernment", "",
                 "The unit declaration selects this variant. These fields omit `before_file`.",
                 "", "## Replacement section", "", "````text",
                 variant.prose["description_no_discernment"].decode(), "````", "",
                 "## Schema descriptions", ""]
        for name, field in schema["properties"].items():
            if name == "des_ask_first" or "File timing applies:" in field.get("description", ""):
                lines.append(f"- `{name}` {field['description']}")
        result["description-no-discernment.md"] = ("\n".join(lines) + "\n").encode()
        result["index.md"] += (
            b"\n[Description without Discernment](description-no-discernment.md)\n")
    return result


def shared_pages(name, raw):
    """Split only the shared block; entry pages contain no repeated judge text."""
    if len(raw) <= 20_000:
        return {name: raw}
    result = {}
    chunks, part, size, fence = [], [], 0, None
    for line in raw.splitlines(keepends=True):
        if len(line) > 18_000:
            raise RubricError("library_catalogue_line_too_large")
        if size + len(line) > 18_000:
            chunks.append(b"".join(part) + (b"````\n" if fence else b""))
            part = [fence] if fence else []
            size = sum(map(len, part))
        part.append(line)
        size += len(line)
        if line.startswith(b"````"):
            fence = None if fence else line
    if part:
        chunks.append(b"".join(part))
    for i, chunk in enumerate(chunks):
        filename = name if i == 0 else name.removesuffix(".md") + f"-{i + 1}.md"
        if i + 1 < len(chunks):
            next_name = name.removesuffix(".md") + f"-{i + 2}.md"
            chunk += f"\n[{i + 2}]({next_name})\n".encode()
        result[filename] = chunk
    return result
