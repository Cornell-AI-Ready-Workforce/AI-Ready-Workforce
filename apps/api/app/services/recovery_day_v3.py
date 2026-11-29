"""Recovery Day v3 unit bytes and pins; older units retain their package paths."""

from functools import cache
from importlib.resources import files

from aiw_scoring.engine_api import compile_unit, unit_pins

RUBRIC = "scenario/study1-draft15.json"
BINDING = "scenario/study1-binding-d15.json"


def recovery_day_v3_unit() -> dict:
    # The app cannot import scripts, so it keeps its own package-to-unit path map.
    paths = {RUBRIC: "schemas/rubrics/study1-draft15.json",
             BINDING: "schemas/rubrics/study1-binding-d15.json",
             **{f"rating/facts-sheet-v1-task{task}.json":
                f"rating/facts-sheet-v1-task{task}.json" for task in (1, 2)}}
    package = files("aiw_scoring")
    return dict(version_label="recovery_day_v3", rubric=RUBRIC, binding=BINDING,
                files={path: package.joinpath(source).read_bytes().decode("utf-8")
                       for path, source in paths.items()})


@cache
def recovery_day_v3_pins() -> dict[str, str]:
    unit = recovery_day_v3_unit()
    return unit_pins(compile_unit(unit["files"], unit["rubric"], unit["binding"]))
