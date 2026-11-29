"""Binding resolution (wiring S7): sha256 pins, refusal codes and the one-shot printout."""

import hashlib
import json
from importlib.resources import files

import pytest

from aiw_scoring import binding_resolution
from aiw_scoring.binding_resolution import (
    BindingResolutionError,
    compute_facts_sha256,
    main,
    resolve_binding,
    shipped_pins,
)
from aiw_scoring.engine_score import check_facts, facts_overlay

# The values the S13 switch one-shot writes to flow_config.scoring_binding. A change to the
# shipped binding or facts sheets changes them, and live scoring then refuses the old pins.
STUDY1 = {
    "id": "study1",
    "binding_sha256": "aa619117abd8b23878de32601abea37b4d4b1e3c56f7320030ae9463f57422c2",
    "facts_sha256": "88e0e064308ceb10677a6deec05a8d47706124e22eb5abd98370dd73efd48ce7",
}
SHEETS = {task: f"rating/facts-sheet-v1-task{task}.json" for task in (1, 2)}


def shipped(path):
    return files("aiw_scoring").joinpath(*path.split("/")).read_bytes()


def flipped(sha):
    return ("0" if sha[0] != "0" else "1") + sha[1:]


def resolve(**changes):
    pins = dict(STUDY1, **changes)
    return resolve_binding(
        pins["id"], binding_sha256=pins["binding_sha256"], facts_sha256=pins["facts_sha256"]
    )


def test_the_study1_pins_match_the_shipped_files():
    assert shipped_pins("study1") == STUDY1


def test_the_helper_values_equal_a_recomputation_from_the_shipped_bytes():
    binding = shipped("schemas/rubrics/study1-binding.json")
    sheets = {task: shipped(path) for task, path in SHEETS.items()}
    task1, task2 = (hashlib.sha256(sheets[task]).hexdigest() for task in (1, 2))
    canonical = f'{{"task1":"{task1}","task2":"{task2}"}}'.encode()
    assert compute_facts_sha256(sheets) == hashlib.sha256(canonical).hexdigest()
    assert compute_facts_sha256({2: sheets[2], 1: sheets[1]}) == compute_facts_sha256(sheets)
    assert shipped_pins("study1") == {
        "id": "study1",
        "binding_sha256": hashlib.sha256(binding).hexdigest(),
        "facts_sha256": hashlib.sha256(canonical).hexdigest(),
    }


def test_correct_pins_resolve_to_what_score_session_needs():
    resolved = resolve()
    assert (resolved.binding_id, resolved.scenario_id) == ("study1", "study1")
    assert (resolved.binding_sha256, resolved.facts_sha256) == (
        STUDY1["binding_sha256"],
        STUDY1["facts_sha256"],
    )
    assert resolved.binding.sha256 == STUDY1["binding_sha256"]
    assert resolved.rubric.binding == resolved.binding
    assert resolved.rubric.specification["revision"] == "draft_13"
    assert sorted(resolved.facts) == [1, 2]
    for task, path in SHEETS.items():
        assert resolved.facts[task] == json.loads(shipped(path))
        check_facts(resolved.rubric, task, resolved.facts[task], facts_overlay(resolved.binding))


@pytest.mark.parametrize("binding_id", ["other", "", "Study1", None])
def test_an_unknown_binding_id_is_refused(binding_id):
    with pytest.raises(BindingResolutionError, match="^scoring_binding_unknown$"):
        resolve(id=binding_id, binding_sha256="0" * 64, facts_sha256="0" * 64)
    with pytest.raises(BindingResolutionError, match="^scoring_binding_unknown$"):
        shipped_pins(binding_id)


BINDING_CODE = "scoring_binding_sha256_mismatch"
FACTS_CODE = "scoring_binding_facts_sha256_mismatch"


@pytest.mark.parametrize(
    "changes,code",
    [
        (dict(binding_sha256=flipped(STUDY1["binding_sha256"])), BINDING_CODE),
        (dict(binding_sha256=STUDY1["binding_sha256"].upper()), BINDING_CODE),
        (dict(binding_sha256=STUDY1["facts_sha256"]), BINDING_CODE),
        (dict(facts_sha256=flipped(STUDY1["facts_sha256"])), FACTS_CODE),
        (dict(facts_sha256=STUDY1["binding_sha256"]), FACTS_CODE),
        # The binding pin is checked first.
        (dict(binding_sha256="0" * 64, facts_sha256="0" * 64), BINDING_CODE),
    ],
)
def test_a_pin_mismatch_is_refused_with_its_code(changes, code):
    with pytest.raises(BindingResolutionError, match=f"^{code}$"):
        resolve(**changes)


def test_a_changed_shipped_facts_sheet_refuses_the_old_pins(monkeypatch):
    real = binding_resolution._package_root

    def changed():
        root = real()
        outside = dict(root.outside)
        outside[SHEETS[2]] += b"\n"
        return type(root)(outside, set())

    monkeypatch.setattr(binding_resolution, "_package_root", changed)
    with pytest.raises(BindingResolutionError, match=f"^{FACTS_CODE}$"):
        resolve()


def test_the_cli_prints_the_reference_and_only_hashes(capsys):
    main(["study1"])
    out = capsys.readouterr().out
    assert json.loads(out) == STUDY1
    assert out.count("\n") == 1


def test_the_cli_refuses_an_unknown_id(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["other"])
    assert exit_info.value.code == 2
    assert capsys.readouterr().out == ""
