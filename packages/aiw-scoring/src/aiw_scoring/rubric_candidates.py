"""Pinned candidates transport on the shared assembly path."""

from copy import deepcopy

from aiw_scoring.rubric import RubricError, _pin, _validate, read_json


def merge_candidates_contract(data, contract, root, receipts):
    """Replace only Discernment generation and add its pinned row transport."""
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

    def without_discernment(value):
        dimensions = [row for row in value["dimensions"] if row["dimension"] != "discernment"]
        return dict(value, dimensions=dimensions)

    if without_discernment(plan) != without_discernment(current):
        raise RubricError("candidates_contract_generation")
    generation["pin"] = deepcopy(contract["generation"])
    if data["prose"].keys() & contract["prose"].keys():
        raise RubricError("candidates_contract_prose")
    data["prose"].update(deepcopy(contract["prose"]))
    taken = {row["id"] for row in data["templates"]}
    for name, kind, key in (("candidates_prompt", "prompt", "template"),
                            ("candidates_rows", "rows", "rows")):
        if name in taken:
            raise RubricError("candidates_contract_template")
        data["templates"].append(dict(id=name, kind=kind, dimension="discernment",
                                      pin=deepcopy(contract[key])))
