"""L630 units assembled from repository files; no external scenario bundle."""

import json

from library_fixture import acme_files, acme_unit
from unit_fixture import BINDING, RUBRIC, recovery_day_files, text

from aiw_scoring.library import load_snapshot, sha
from aiw_scoring.library_selection import library_choice_for
from aiw_scoring.unit import compile_unit

PREFIX = "src/aiw_research/schemas/"
ACME_RUBRIC = "scenario/acme_ferry-rubric.json"
ACME_BINDING = "scenario/acme_ferry-binding.json"


def pin(path):
    return dict(file=PREFIX + path, block="document", sha256=sha(text("schemas/" + path).encode()))


def recovery_files():
    return {**recovery_day_files(), RUBRIC: text("schemas/rubrics/study1-draft13-l630.json")}


def recovery_unit():
    return compile_unit(recovery_files(), RUBRIC, BINDING)


def acme_v8_files(snapshot="s1"):
    result = acme_files()
    data = json.loads(result[ACME_RUBRIC])
    data.pop("exclude_items")
    data["library"] = library_choice_for(acme_unit())
    data["library"]["items"].pop("del_5")
    if snapshot == "s2":
        engine = json.loads(text("schemas/rubrics/study1-draft13-l630.json"))
        data["base"] = engine["base"]
        data["description_contract"]["generation"] = engine["description_contract"]["generation"]
        data["library"]["snapshot"] = pin("library/snapshots/s2.json")
        items = load_snapshot("s2")["items"]
        data["library"]["items"] = {key: items[key] for key in data["library"]["items"]}
    result[ACME_RUBRIC] = json.dumps(data)
    return result


def acme_v8_unit(snapshot="s1"):
    return compile_unit(acme_v8_files(snapshot), ACME_RUBRIC, ACME_BINDING)
