"""Resolve a production scoring binding reference to the shipped binding, rubric and facts.

A steps_v1 family names its binding in flow_config.scoring_binding:
{"id": str, "binding_sha256": str, "facts_sha256": str}. The study family uses a shipped binding,
so the package ships each registered binding with its derivation rubric and its approved facts
sheets. resolve_binding checks both pins against
the shipped bytes before it compiles anything, so a package that ships other bytes
refuses the reference.

binding_sha256 is the sha256 of the shipped binding file bytes (ScenarioBinding.sha256).
facts_sha256 is the sha256 of the canonical JSON of {"task<N>": sha256 hex of the task N
facts sheet bytes}, with one key for each task the binding names: keys sorted, separators
"," and ":", ASCII. For study1 the document is {"task1": ..., "task2": ...}.

``python -m aiw_scoring.binding_resolution <id>`` prints the reference of a shipped
binding as JSON (id and the 2 sha256 values only). Errors are BindingResolutionError
with a fixed code and no input value.
"""

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from aiw_scoring.rubric import _package_root, _read, load_package_rubric, read_json
from aiw_scoring.scenario_binding import ScenarioBinding, load_package_binding


class BindingResolutionError(ValueError):
    """A scoring binding reference the package cannot serve. The message is the code."""


@dataclass(frozen=True)
class _Shipped:
    binding: str
    rubric: str
    sheets: Mapping[int, str]


# The package ships only the Study 1 binding.
# A scoring unit carries its own binding.
# ``binding`` and each ``sheets`` value are pin paths. load_package_binding refuses
# a sheet the binding does not name. ``rubric`` is a load_package_rubric name.
SHIPPED = MappingProxyType(
    {
        "study1": _Shipped(
            binding="src/aiw_research/schemas/rubrics/study1-binding.json",
            rubric="study1-draft13.json",
            sheets=MappingProxyType(
                {task: f"rating/facts-sheet-v1-task{task}.json" for task in (1, 2)}
            ),
        )
    }
)


@dataclass(frozen=True)
class ResolvedBinding:
    """What score_session needs for a session of the bound scenario.

    Pass ``facts[records.task]`` as score_session(facts=...), ``rubric`` as rubric and
    ``scenario_id`` as scenario_id. ``rubric`` is the derivation rubric bound to
    ``binding``. ``facts`` holds one approved facts sheet per task the binding names.
    """

    binding_id: str
    scenario_id: str
    binding_sha256: str
    facts_sha256: str
    binding: ScenarioBinding
    rubric: Any
    facts: Mapping[int, dict]

    @property
    def library_questions(self) -> Mapping[str, str]:
        return self._library_wording("questions")

    @property
    def library_phrases(self) -> Mapping[str, str]:
        return self._library_wording("phrases")

    def _library_wording(self, key: str) -> Mapping[str, str]:
        from aiw_scoring.library_runtime import choice_of, runtime

        if choice_of(self.rubric) is None:
            return {}
        return dict(runtime(self.rubric).snapshot.get(key, {}))


def compute_facts_sha256(sheets: Mapping[int, bytes]) -> str:
    """The facts_sha256 pin of a binding reference from its facts sheet bytes by task."""
    document = {f"task{task}": hashlib.sha256(raw).hexdigest() for task, raw in sheets.items()}
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _shipped(binding_id: str) -> tuple[_Shipped, bytes, dict[int, bytes]]:
    if not isinstance(binding_id, str) or binding_id not in SHIPPED:
        raise BindingResolutionError("scoring_binding_unknown")
    entry = SHIPPED[binding_id]
    root = _package_root()
    sheets = {task: _read(root, pin) for task, pin in entry.sheets.items()}
    return entry, _read(root, entry.binding), sheets


def shipped_pins(binding_id: str) -> dict[str, str]:
    """The flow_config.scoring_binding value of a shipped binding, from its shipped files."""
    _, raw, sheets = _shipped(binding_id)
    return {
        "id": binding_id,
        "binding_sha256": hashlib.sha256(raw).hexdigest(),
        "facts_sha256": compute_facts_sha256(sheets),
    }


def resolve_binding(binding_id: str, *, binding_sha256: str, facts_sha256: str) -> ResolvedBinding:
    """Load a shipped binding, its rubric and its facts after both pins match the shipped bytes.

    Refuses scoring_binding_unknown, scoring_binding_sha256_mismatch and
    scoring_binding_facts_sha256_mismatch, in that order. A shipped file that fails its
    own load check raises the RubricError code of load_package_binding or
    load_package_rubric.
    """
    entry, raw, sheets = _shipped(binding_id)
    if hashlib.sha256(raw).hexdigest() != binding_sha256:
        raise BindingResolutionError("scoring_binding_sha256_mismatch")
    if compute_facts_sha256(sheets) != facts_sha256:
        raise BindingResolutionError("scoring_binding_facts_sha256_mismatch")
    outside = {entry.sheets[task]: data for task, data in sheets.items()}
    binding = load_package_binding(entry.binding, outside_pins=outside)
    rubric = load_package_rubric(entry.rubric, outside_pins={}, binding=binding)
    return ResolvedBinding(
        binding_id=binding_id,
        scenario_id=binding.specification["scenario_id"],
        binding_sha256=binding_sha256,
        facts_sha256=facts_sha256,
        binding=binding,
        rubric=rubric,
        facts=MappingProxyType({task: read_json(data) for task, data in sheets.items()}),
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Print the flow_config.scoring_binding value of a shipped binding."
    )
    parser.add_argument("binding_id", choices=sorted(SHIPPED))
    args = parser.parse_args(argv)
    print(json.dumps(shipped_pins(args.binding_id), sort_keys=True))


if __name__ == "__main__":
    main()
