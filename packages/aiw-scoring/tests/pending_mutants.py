"""Apply declared semantic mutations to repinned copies with stable row identities."""

import json
from pathlib import Path

from rubric_fixture import inline_document, repin, write_document

from aiw_scoring.rubric import DEFAULT_RUBRIC


def pending_cases():
    return json.loads(Path(__file__).with_name("rubric_pending_engine.json").read_bytes())


def element_ids(value, pointer):
    identities, path = {}, ""
    for token in pointer.split("/")[1:]:
        key = token.replace("~1", "/").replace("~0", "~")
        path += "/" + token
        if isinstance(value, list):
            value = value[int(key)]
            identities[path] = value["id"] if isinstance(value, dict) and "id" in value else value
        else:
            value = value[key]
    if not pointer and isinstance(value, list):
        identities.update({f"/{i}": row["id"] for i, row in enumerate(value)})
    return identities


def replace_value(value, case):
    assert element_ids(value, case["json_path"]) == case["element_ids"], (
        "mutant_element_id_mismatch",
        case["id"],
    )
    keys = [key.replace("~1", "/").replace("~0", "~") for key in case["json_path"].split("/")[1:]]
    parent = value
    for key in keys[:-1]:
        parent = parent[int(key)] if isinstance(parent, list) else parent[key]
    key = int(keys[-1]) if keys and isinstance(parent, list) else keys[-1] if keys else None
    old = parent[key] if keys else value
    assert type(old) is type(case["old_value"]) and old == case["old_value"], case["id"]
    assert old != case["new_value"], case["id"]
    if keys:
        parent[key] = case["new_value"]
        return value
    return case["new_value"]


def write_mutant(root, case):
    path = write_document(root, inline_document())
    document = json.loads(path.read_bytes())
    reference = next(
        (
            value["$include"]
            for value in document.values()
            if isinstance(value, dict)
            and "$include" in value
            and value["$include"]["file"] == case["file"]
        ),
        None,
    )
    if reference:
        value = json.loads((root / case["file"]).read_bytes())
        repin(
            root, reference, json.dumps(replace_value(value, case), separators=(",", ":")).encode()
        )
    else:
        assert case["file"].endswith("/" + DEFAULT_RUBRIC.name)
        document = replace_value(document, case)
    path.write_text(json.dumps(document, separators=(",", ":")))
    return path
