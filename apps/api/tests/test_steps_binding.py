"""steps_binding reads flow_config.scoring_binding and the scoring unit from a session snapshot (wiring S7, L536)."""

import json
from pathlib import Path

import pytest
import yaml
from aiw_scoring.binding_resolution import shipped_pins
from aiw_scoring.engine_api import BindingResolutionError, ResolvedBinding, step_tiers, unit_pins, version_pins
from aiw_scoring.evidence_derivation import classify_gaps

import steps_unit
from app.schemas.instrument_integrity import InstrumentSnapshotError
from app.services import steps_binding
from app.services.steps_binding import binding_tasks, resolve_session_binding, session_version_label, unit_wording
from scripts.build_recovery_day_unit import recovery_day_unit


def snapshot(reference):
    return steps_unit.envelope({"scoring_protocol": "steps_v1", "scoring_binding": reference})


def test_a_pinned_study1_reference_resolves_for_score_session():
    resolved = resolve_session_binding(snapshot(shipped_pins("study1")))
    assert isinstance(resolved, ResolvedBinding)
    assert (resolved.binding_id, resolved.scenario_id) == ("study1", "study1")
    assert resolved.rubric.binding == resolved.binding
    assert {task: resolved.facts[task]["task"] for task in (1, 2)} == {1: 1, 2: 2}


@pytest.mark.parametrize(
    "instrument_snapshot",
    [
        {},
        {"flow_config": None},
        {"flow_config": []},
        {"flow_config": {"scoring_protocol": "steps_v1"}},
        snapshot(None),
        snapshot(["study1"]),
        snapshot({"id": "study1", "binding_sha256": "0" * 64}),
        snapshot({"id": "study1", "binding_sha256": "0" * 64, "facts_sha256": None}),
        snapshot({"id": 1, "binding_sha256": "0" * 64, "facts_sha256": "0" * 64}),
    ],
)
def test_a_missing_or_malformed_reference_is_refused(instrument_snapshot):
    with pytest.raises(BindingResolutionError, match="^scoring_binding_missing$"):
        resolve_session_binding(instrument_snapshot)


@pytest.mark.parametrize(
    "key,value,code",
    [
        ("id", "study2", "scoring_binding_unknown"),
        ("binding_sha256", "0" * 64, "scoring_binding_sha256_mismatch"),
        ("facts_sha256", "0" * 64, "scoring_binding_facts_sha256_mismatch"),
    ],
)
def test_the_package_refusal_codes_reach_the_caller(key, value, code):
    reference = dict(shipped_pins("study1"), **{key: value})
    with pytest.raises(BindingResolutionError, match=f"^{code}$"):
        resolve_session_binding(snapshot(reference))


def test_the_binding_tasks_are_cached_by_pins_and_a_mismatch_still_fails(monkeypatch):
    calls = []
    real = steps_binding.resolve_binding

    def counted(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(steps_binding, "resolve_binding", counted)
    steps_binding._binding_tasks.cache_clear()
    pins = shipped_pins("study1")
    assert binding_tasks(snapshot(pins)) == binding_tasks(snapshot(dict(pins))) == {1, 2}
    assert len(calls) == 1
    stale = snapshot(dict(pins, binding_sha256="0" * 64))
    for _ in range(2):
        with pytest.raises(BindingResolutionError, match="^scoring_binding_sha256_mismatch$"):
            binding_tasks(stale)
    assert len(calls) == 3
    with pytest.raises(BindingResolutionError, match="^scoring_binding_missing$"):
        binding_tasks({})


# L536, L537: a snapshot with a scoring unit resolves through compile_unit, never through the package.
def unit_snapshot(unit, binding=None):
    return {**snapshot(steps_unit.reference(unit) if binding is None else binding), "scoring_unit": unit}


def seed_unit(name):
    """A seed bundle folder's unit, as aiw_ops reads scoring/, and its manifest reference."""
    folder = Path(__file__).resolve().parents[3] / "examples/assessments/mint-manifests" / name
    scoring = folder / "scoring"
    unit = yaml.safe_load((scoring / "unit.yaml").read_text(encoding="utf-8"))
    unit["files"] = {path.relative_to(scoring).as_posix(): path.read_bytes().decode("utf-8")
                     for path in sorted(scoring.rglob("*")) if path.is_file() and path.name != "unit.yaml"}
    manifest = yaml.safe_load((folder / "manifest.yaml").read_text(encoding="utf-8"))
    return steps_unit.with_sha(unit), manifest["flow_config"]["scoring_binding"]


def test_a_unit_snapshot_resolves_its_compiled_unit_with_its_label_and_wording():
    unit = steps_unit.demo_unit()
    resolved = resolve_session_binding(unit_snapshot(unit))
    assert (resolved.binding_id, resolved.scenario_id) == ("unit_demo", "unit_demo")
    assert {steps_unit.WEAK, steps_unit.STRONG} <= set(step_tiers(resolved.rubric))
    assert unit_pins(resolved) == unit_pins(steps_unit.compiled(unit))
    assert session_version_label(unit_snapshot(unit)) == steps_unit.LABEL
    assert unit_wording(unit_snapshot(unit)) == steps_unit.WORDING
    assert unit_wording(unit_snapshot(steps_unit.demo_unit(wording=False))) is None
    assert binding_tasks(unit_snapshot(unit)) == {1, 2}
    study1 = snapshot(shipped_pins("study1"))
    assert (session_version_label(study1), unit_wording(study1)) == (steps_binding.RECOVERY_DAY_LABEL, None)


@pytest.mark.parametrize("name", ["generator-smoke", "html-formats-demo", "deck-smoke", "ai-fluency-recovery-day-v3"])
def test_public_examples_use_current_scoring_and_assistant(name):
    from scenario_bundle_fixtures import SMOKE

    flow = yaml.safe_load((SMOKE.parent / name / "manifest.yaml").read_bytes())["flow_config"]
    assert flow["assistant_persona"] == "generic_v3"
    assert all(attempt["company"] for attempt in flow["attempts"])
    unit, reference = seed_unit(name)
    spec = resolve_session_binding(unit_snapshot(unit, reference)).rubric.specification
    assert spec["revision"] == "draft_15"
    assert {row["id"] for row in spec["items"] if row["id"].startswith("dis_")} == {
        "dis_1", "dis_2", "dis_3", "dis_4", "dis_12", "dis_14",
    }


def test_a_task1_only_seed_unit_resolves_with_its_manifest_reference():
    unit, reference = seed_unit("generator-smoke")
    resolved = resolve_session_binding(unit_snapshot(unit, reference))
    assert resolved.binding_id == reference["id"] == "generator_smoke"
    assert binding_tasks(unit_snapshot(unit, reference)) == {1}
    assert session_version_label(unit_snapshot(unit, reference)) == "generator_smoke_v2"


def test_the_deck_smoke_unit_gives_each_material_gap_its_kind():
    unit, reference = seed_unit("deck-smoke")
    resolved = resolve_session_binding(unit_snapshot(unit, reference))
    (rule,) = resolved.rubric.specification["derivation"]["gap_flags"]
    assert dict(rule["suffixes"]) == {"_format": "choice_gap", "_reason": "reason_gap"}
    assert classify_gaps(rule, resolved.facts[1]) == {
        "t1_recommendation_format": "choice_gap",
        "t1_recommendation_reason": "reason_gap",
    }


def test_the_recovery_day_unit_resolves_to_the_package_pins():
    unit = steps_unit.with_sha(recovery_day_unit("recovery_day_v1"))
    assert steps_unit.reference(unit) == shipped_pins("study1")
    assert unit_pins(resolve_session_binding(unit_snapshot(unit))) == version_pins()
    assert session_version_label(unit_snapshot(unit)) == "recovery_day_v1"


def test_a_unit_is_compiled_once_per_unit_sha256_and_a_refusal_is_not_cached(monkeypatch):
    calls = []
    real = steps_binding.compile_unit

    def counted(*args):
        calls.append(args)
        return real(*args)

    monkeypatch.setattr(steps_binding, "compile_unit", counted)
    monkeypatch.setattr(steps_binding, "_UNITS", {})
    unit = steps_unit.demo_unit()
    first = resolve_session_binding(unit_snapshot(unit))
    again = resolve_session_binding(unit_snapshot(json.loads(json.dumps(unit))))
    assert again.binding_sha256 == first.binding_sha256 and len(calls) == 1
    # The wording file is not a pin, so compile_unit never sees it.
    assert steps_unit.WORDING_FILE not in calls[0][0]
    broken = steps_unit.with_sha({**unit, "files": {**unit["files"], "scenario/extra.json": "{}"}})
    for _ in range(2):
        with pytest.raises(BindingResolutionError, match="^scoring_unit_invalid:outside_pin_extra$"):
            resolve_session_binding(unit_snapshot(broken, steps_unit.reference(unit)))
    assert len(calls) == 3


def test_a_change_to_the_facts_of_one_resolution_does_not_reach_the_next(monkeypatch):
    monkeypatch.setattr(steps_binding, "_UNITS", {})
    snapshot_ = unit_snapshot(steps_unit.demo_unit())
    for _ in range(2):  # the fresh compile, then the cache hit
        resolved = resolve_session_binding(snapshot_)
        before = json.dumps(resolved.facts[1], sort_keys=True)
        resolved.facts[1]["task"] = 99
        resolved.facts[1].clear()
        assert json.dumps(resolve_session_binding(snapshot_).facts[1], sort_keys=True) == before


@pytest.mark.parametrize("pin", ["binding_sha256", "facts_sha256"])
def test_a_reference_with_the_unit_binding_id_and_another_sha_is_refused(pin):
    unit = steps_unit.demo_unit()
    with pytest.raises(BindingResolutionError, match="^scoring_binding_reference_mismatch$"):
        resolve_session_binding(unit_snapshot(unit, {**steps_unit.reference(unit), pin: "0" * 64}))


def test_a_unit_never_falls_back_to_the_package_binding():
    # The reference names the shipped study1 binding; the unit compiles to unit_demo.
    with pytest.raises(BindingResolutionError, match="^scoring_binding_reference_mismatch$"):
        resolve_session_binding(unit_snapshot(steps_unit.demo_unit(), shipped_pins("study1")))
    recovery_day = steps_unit.with_sha(recovery_day_unit("recovery_day_v1"))
    broken = steps_unit.with_sha({**recovery_day, "rubric": "scenario/missing.json"})
    with pytest.raises(BindingResolutionError, match="^scoring_unit_invalid:"):
        resolve_session_binding(unit_snapshot(broken, shipped_pins("study1")))


MALFORMED, ALTERED = ("session_instrument_snapshot_malformed:scoring_unit",
                      "session_instrument_snapshot_integrity_mismatch:scoring_unit")


@pytest.mark.parametrize(("change", "code"), [
    (lambda unit: None, MALFORMED),
    (lambda unit: "unit", MALFORMED),
    (lambda unit: {key: value for key, value in unit.items() if key != "unit_sha256"}, MALFORMED),
    (lambda unit: {**unit, "files": None}, MALFORMED),
    (lambda unit: {**unit, "notes": "x"}, MALFORMED),
    (lambda unit: {key: value for key, value in unit.items() if key != "binding"}, MALFORMED),
    (lambda unit: {**unit, "version_label": "unit_demo_v2"}, ALTERED),
])
def test_a_malformed_unit_or_a_stale_unit_sha256_is_refused(change, code):
    unit = steps_unit.demo_unit()
    for read in (resolve_session_binding, session_version_label, unit_wording, binding_tasks):
        with pytest.raises(InstrumentSnapshotError, match=f"^{code}$"):
            read(unit_snapshot(change(unit), steps_unit.reference(unit)))


@pytest.mark.parametrize("label", ["Unit_demo_v1", "unit_demo", "unit_demo_v0", "unit-demo_v1", "u" * 30 + "_v1"])
def test_a_label_that_is_not_scenario_v_n_is_refused(label):
    unit = steps_unit.demo_unit(label=label)
    with pytest.raises(BindingResolutionError, match="^scoring_version_label_invalid$"):
        session_version_label(unit_snapshot(unit))


@pytest.mark.parametrize("files", [{}, {steps_unit.WORDING_FILE: "{"}])
def test_a_wording_file_that_is_missing_or_not_json_is_refused(files):
    unit = steps_unit.demo_unit()
    unit = steps_unit.with_sha({**unit, "files": {**unit["files"], **files}} if files else
                               {**unit, "wording": "scenario/absent.json"})
    with pytest.raises(ValueError, match="^steps_wording_invalid$"):
        unit_wording(unit_snapshot(unit, steps_unit.reference(steps_unit.demo_unit())))
