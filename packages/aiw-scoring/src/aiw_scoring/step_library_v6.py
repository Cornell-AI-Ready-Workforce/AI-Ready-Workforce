"""Assemble conditional library blocks and schemas from the frozen text specs."""

import json
import re
from pathlib import Path

from aiw_scoring.hashes import digest
from aiw_scoring.step_derive import DIMENSIONS
from aiw_scoring.step_schema import compile_prompt

BASELINE = Path(__file__).parent / "schemas" / "steps_v6"
PLACEHOLDERS = ("{{FACTS_SHEET}}", "{{PACKET}}", "{{DIMENSION_INSTRUCTIONS}}")


def library_specs(directory=BASELINE):
    result = {}
    for path in sorted((directory / "library").glob("*.spec.txt")):
        item = path.name.removesuffix(".spec.txt")
        text = path.read_text()
        trigger = re.search(r'active when facts\["(\w+)"\] is a non-empty list', text)
        if trigger is None:
            raise ValueError(f"library_trigger_missing: {item}")
        result[item] = dict(text=text, trigger=trigger[1], path=path.with_name(f"{item}.txt"))
    return result


def active_library(facts, directory=BASELINE):
    return tuple(
        item for item, spec in library_specs(directory).items() if facts.get(spec["trigger"])
    )


def _blocks(path):
    blocks, name, lines = {}, None, []
    for line in path.read_text().splitlines(keepends=True):
        if line.rstrip("\n") == "=== end ===":
            if name is None:
                raise ValueError(f"library_unmatched_end: {path.name}")
            blocks[name] = "".join(lines)
            name = None
        elif match := re.fullmatch(r"=== (P\d+) .+ ===\n?", line):
            if name is not None or match[1] in blocks:
                raise ValueError(f"library_duplicate_block: {path.name} {match[1]}")
            name, lines = match[1], []
        elif name is not None:
            lines.append(line)
    if name is not None:
        raise ValueError(f"library_unclosed_block: {path.name} {name}")
    return blocks


def _after(values, anchor, added):
    if values.count(anchor) != 1 or added in values:
        raise ValueError(f"library_schema_anchor: {anchor}")
    values.insert(values.index(anchor) + 1, added)


def _schema(files, text):
    if "3. Schema field (" not in text:
        return
    section = text.split("3. Schema field (", 1)[1].split("\n4.", 1)[0]
    name = section.split(",", 1)[0]

    def line(pattern, label):
        match = re.search(pattern, section)
        if match is None:
            raise ValueError(f"library_schema_missing_line: {name} {label}")
        return match

    schema = json.loads(files[name])
    description = line(r'- description: replace with .*?: (".*")', "description")
    schema["description"] = json.loads(description[1])
    required = line(r'- required: insert "(\w+)" after "(\w+)"', "required")
    field, anchor = required.groups()
    _after(schema["required"], anchor, field)
    props = line(r"- properties: insert this field after (\w+), before (\w+):", "properties")
    if list(schema["properties"]).count(props[1]) != 1:
        raise ValueError(f"library_schema_anchor: {props[1]}")
    definition_line = line(rf'"{re.escape(field)}": \{{', field)
    start = definition_line.start() + len(f'"{field}": ')
    definition, _ = json.JSONDecoder().raw_decode(section[start:])
    pairs = list(schema["properties"].items())
    position = [key for key, _ in pairs].index(props[1]) + 1
    if position == len(pairs) or pairs[position][0] != props[2]:
        raise ValueError(f"library_schema_anchor: {props[2]}")
    pairs.insert(position, (field, definition))
    schema["properties"] = dict(pairs)
    enum = line(r'- (cannot_assess_items\..*?\.enum): insert "(\w+)" after "(\w+)"', "enum")
    node = schema["properties"]
    for key in enum[1].split("."):
        node = node[key]
    _after(node, enum[3], enum[2])
    files[name] = (json.dumps(schema, ensure_ascii=False, indent=1) + "\n").encode()


def assemble(files, facts, directory=BASELINE):
    """Return base bytes unchanged when inactive; match anchors on base lines only."""
    result = dict(files)
    operations = {}
    for item, spec in library_specs(directory).items():
        if not facts.get(spec["trigger"]):
            continue
        blocks = _blocks(spec["path"])
        used = set()
        for line in spec["text"].splitlines():
            if not re.match(r"P\d+ ", line):
                continue
            block, names, operation, anchor = (p.strip() for p in line.split(" | "))
            block = block.split()[0]
            if block not in blocks:
                raise ValueError(f"library_block_missing: {item} {block}")
            used.add(block)
            starts = anchor.startswith("starts ")
            anchor = json.loads(anchor.removeprefix("starts "))
            for name in names.split(", "):
                if name not in files or operation not in (
                    "insert before",
                    "insert after",
                    "replace",
                ):
                    raise ValueError(f"library_operation: {item} {block} {name}")
                lines = files[name].decode().splitlines(keepends=True)
                matches = [
                    i
                    for i, value in enumerate(lines)
                    if (
                        value.rstrip("\n").startswith(anchor)
                        if starts
                        else value.rstrip("\n") == anchor
                    )
                ]
                if len(matches) != 1:
                    raise ValueError(
                        f"library_anchor: {item} {block} {name}: {len(matches)} matches"
                    )
                operations.setdefault((name, matches[0]), []).append((operation, blocks[block]))
        if unused := blocks.keys() - used:
            raise ValueError(f"library_block_unused: {item} {sorted(unused)}")
        _schema(result, spec["text"])
    for name in {name for name, _ in operations}:
        lines = []
        for i, line in enumerate(files[name].decode().splitlines(keepends=True)):
            ops = operations.get((name, i), [])
            replacements = [body for op, body in ops if op == "replace"]
            if len(replacements) > 1:
                raise ValueError(f"library_replace_conflict: {name}:{i + 1}")
            lines.extend(body for op, body in ops if op == "insert before")
            lines.append(replacements[0] if replacements else line)
            lines.extend(body for op, body in ops if op == "insert after")
        result[name] = "".join(lines).encode()
    return result


def load_prompts(directory: Path, *, facts=None) -> tuple[str, dict, dict]:
    names = ["template.txt", *(f"{d}{ext}" for d in DIMENSIONS for ext in (".txt", ".schema.json"))]
    files = {name: (directory / name).read_bytes() for name in names}
    if facts is not None:
        files = assemble(files, facts, directory)
    template = files["template.txt"].decode("utf-8")
    if any(template.count(p) != 1 for p in PLACEHOLDERS) or set(
        re.findall(r"\{\{.*?\}\}", template)
    ) != set(PLACEHOLDERS):
        raise ValueError("template must contain exactly the three placeholders, each once")
    prompts = {}
    for dim in DIMENSIONS:
        schema = json.loads(files[f"{dim}.schema.json"])
        prompts[dim] = compile_prompt(schema, files[f"{dim}.txt"].decode("utf-8"))
        if facts is None and (directory / "library").is_dir():
            prompts[dim]["library_directory"] = str(directory)
    return template, prompts, {name: digest(data) for name, data in files.items()}


def effective_prompt(prompt, dim, facts):
    """Use the same conditional schema in transport, repair, resume and panel validation."""
    directory = prompt.get("library_directory")
    if directory is None:
        return prompt
    return load_prompts(Path(directory), facts=facts)[1][dim]
