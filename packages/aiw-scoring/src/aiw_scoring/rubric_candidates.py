"""Pinned candidates transport on the shared assembly path."""

from copy import deepcopy

from aiw_scoring.rubric import RubricError, _pin, _validate, read_json


def is_draft16(rules):
    # Scenario revisions may have their own names. The engine locks the generation pin.
    contract = rules.get("candidates_contract")
    return bool(contract and contract["generation"]["file"].endswith(
        "/study1-draft16-generation.json"))


def merge_candidates_contract(data, contract, root, receipts):
    """Install pinned candidate rows and the generation inputs for this contract."""
    from aiw_scoring.candidates import BUILDERS

    if contract["dimension"] != "discernment":
        raise RubricError("candidates_contract_dimension")
    if contract["builder"] not in BUILDERS:
        raise RubricError("candidates_contract_builder")
    generation = next(row for row in data["templates"] if row["kind"] == "generation")
    plan = read_json(_pin(root, contract["generation"], receipts))
    try:
        _validate(plan, "generation.schema.json")
    except RubricError as exc:
        raise RubricError("candidates_contract_generation") from exc
    current = read_json(_pin(root, generation["pin"], {}))

    prose = deepcopy(contract["prose"])
    if "delegation_d16" in prose:
        data["prose"]["delegation"] = prose.pop("delegation_d16")
        wire = next(row for row in data["templates"] if row["id"] == "delegation_wire")
        wire["pin"] = prose.pop("delegation_wire_d16")
        size = len(_pin(root, data["prose"]["delegation"], {}))
        delegation = next(row for row in current["dimensions"] if row["dimension"] == "delegation")
        delegation["sections"] = [dict(prose="delegation", range=[0, size], when="always")]

    def without_discernment(value):
        dimensions = [row for row in value["dimensions"] if row["dimension"] != "discernment"]
        return dict(value, dimensions=dimensions)

    if without_discernment(plan) != without_discernment(current):
        raise RubricError("candidates_contract_generation")
    generation["pin"] = deepcopy(contract["generation"])
    if data["prose"].keys() & prose.keys():
        raise RubricError("candidates_contract_prose")
    data["prose"].update(prose)
    taken = {row["id"] for row in data["templates"]}
    for name, kind, key in (("candidates_prompt", "prompt", "template"),
                            ("candidates_rows", "rows", "rows")):
        if name in taken:
            raise RubricError("candidates_contract_template")
        data["templates"].append(dict(id=name, kind=kind, dimension="discernment",
                                      pin=deepcopy(contract[key])))


def description_without_discernment(base):
    """Apply the unit's timing rule to both admission and scoring before selection."""
    import re
    from dataclasses import replace

    from aiw_scoring.rubric import _freeze
    from aiw_scoring.rubric_derivation import thaw

    data = thaw(base.specification)
    data["description_any_time"] = True
    for row in data["items"]:
        if row["dimension"] == "description" and "before_file" in row["filters"]:
            row["filters"].remove("before_file")
    templates = dict(base.templates)
    templates["description_wire"] = re.sub(
        rb"File timing applies: list an act when[^.]*\.",
        b"File timing applies: list an act before and after the AI writes the file.",
        templates["description_wire"],
    )
    templates["description_wire"] = re.sub(
        rb"An act that tells the AI to ask first[^.]*\. "
        rb"An act on the style of the AI's replies[^.]*\.",
        b"An act counts before and after the AI writes the file.",
        templates["description_wire"],
    )
    return replace(base, specification=_freeze(data), templates=_freeze(templates))
