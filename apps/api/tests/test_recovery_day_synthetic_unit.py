"""Verify the synthetic Recovery Day one-shots and the shipped scoring unit."""

import hashlib
import io
import json
import re
from contextlib import redirect_stdout
from pathlib import Path

import yaml
import pytest
from aiw_scoring.binding_resolution import shipped_pins
from aiw_scoring.engine_api import compile_unit, unit_pins, unit_sha256

from app.schemas.scoring_units import ScoringUnit
from scripts import build_recovery_day_unit as build
from scripts.aiw_ops import scenario_bundles

from tests.recovery_day_sql_scope import SYNTHETIC_ONE_SHOTS as ONE_SHOTS

RUNBOOKS = ONE_SHOTS
UNIT, SWITCH = (ONE_SHOTS / f"recovery-day-{name}.sql" for name in ("unit", "steps-switch"))
LITERAL = re.compile(r"(?<=\n    unit_text CONSTANT text := \$unit\$).*?(?=\$unit\$;\n)", re.S)
LITERAL_BYTES = re.compile(LITERAL.pattern.encode(), re.S)
SHA = re.compile(r"(?<=\n    expected_sha CONSTANT text := ')[0-9a-f]{64}(?=';\n)")
# The statements, not the header comments: the target family and the tenant that scopes forced RLS.
TARGETS = re.compile(r"^    target_family CONSTANT text := '([^']*)';$|^SET LOCAL app\.current_tenant_id = '([^']*)';$", re.M)
BINDING = re.compile(r"target_binding CONSTANT jsonb := '([^']*)';")
V3_PINS = {
    "rubric_sha256": "7efeb2782e179338a399577b81c8612b2af57504c6fb4969bef2623f5980cdf9",
    "prompt_sha256": "0512142e5dcb7ecb8fd4abf6fd7fc0695fae6870c83a7efd3aa41377d7a7bce1",
    "levels_table_sha256": "aecef4ee0ad7637c8ce2b83f934be13872f254e73386fd48f24edff2d5c12899",
    "binding_sha256": "ed3a1fdc5f49818973f1018d24f0e288f366568e514c3200891175e71d1a304d",
    "tier_source_sha256": "4aab54a287626ce0157da20cdb010502fa9e9edef031f5a98a35f2ce88659114",
    "facts_sha256": "88e0e064308ceb10677a6deec05a8d47706124e22eb5abd98370dd73efd48ce7",
}
V3_UNIT_SHA256 = "27d3ba3d7b1ee38c96a4e68ba23dbadbe49e75b93cc519387ca8e75037d7b2a2"


def test_v3_builder_pins_and_candidates_prompt_match_golden(tmp_path, monkeypatch):
    from aiw_scoring import version_pins

    unit, printed = build_output(tmp_path, "recovery_day_v3")
    assert printed == unit_sha256(unit) == V3_UNIT_SHA256
    prompts, canonical = [], version_pins._canonical

    def capture(value):
        if "candidates" in value:
            prompts.append(value["candidates"])
        return canonical(value)

    monkeypatch.setattr(version_pins, "_canonical", capture)
    assert unit_pins(compile_unit(unit["files"], unit["rubric"], unit["binding"])) == V3_PINS
    assert prompts == [dict(discernment=dict(
        template="7a934762285a6e88df24adc08f35769469306ae7d504a765f6b0807dac4d95c0",
        schema="caa5acd107b1a2e7e959507fe08046ea8061d70e99781445a8f815ba33dccd81"))] * 2


def _read_mapping(path, required):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _text(path: Path) -> str:
    # read_bytes, not read_text: newline translation would change the bytes the runner sends.
    return path.read_bytes().decode("utf-8")


def canonical(unit: dict) -> str:
    """The text that aiw_scoring.unit.unit_sha256 hashes; the tests check that both give one sha."""
    kept = {key: value for key, value in unit.items() if not (key in ("tiers", "wording") and value is None)}
    return json.dumps(kept, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def build_output(folder: Path, label: str) -> tuple[dict, str]:
    """(the unit in the folder, the unit_sha256 it prints) after build_recovery_day_unit.py runs on a new bundle."""
    (folder / "manifest.yaml").write_text("name: Recovery Day\n", encoding="utf-8")
    printed = io.StringIO()
    with redirect_stdout(printed):
        build.main([str(folder), "--version-label", label])
    unit = scenario_bundles.scoring_folder.read(folder, _read_mapping, ("materials", "publish.yaml"))
    assert unit is not None
    return unit, printed.getvalue().strip()


def _replaced(pattern: re.Pattern[str], value: str, script: str) -> str:
    # A function replacement keeps the backslashes of the JSON escapes as they are.
    script, count = pattern.subn(lambda _match: value, script)
    assert count == 1, pattern.pattern
    return script


def rendered(script: str, literal: str | None, sha: str) -> str:
    """script with the unit literal (when literal is not None) and expected_sha written in."""
    # A literal with either dollar-quote tag would end the DO block or the literal early.
    assert literal is None or ("$$" not in literal and "$unit$" not in literal)
    if literal is not None:
        script = _replaced(LITERAL, literal, script)
    return _replaced(SHA, sha, script)


def test_the_one_shot_holds_the_unit_that_the_build_script_writes(tmp_path):
    unit, printed = build_output(tmp_path, "recovery_day_v1")
    literal = canonical(unit)
    built = literal.encode("utf-8")
    assert hashlib.sha256(built).hexdigest() == unit_sha256(unit) == printed
    # The full literal bytes in the file, and their sha, against the build output.
    [stored] = LITERAL_BYTES.findall(UNIT.read_bytes())
    assert stored == built and hashlib.sha256(stored).hexdigest() == printed
    unit_script = _text(UNIT)
    assert SHA.findall(unit_script) == [printed]
    assert rendered(unit_script, literal, printed) == unit_script


def test_the_literal_is_the_unit_that_a_snapshot_carries():
    [literal] = LITERAL.findall(_text(UNIT))
    unit = ScoringUnit.model_validate_json(literal)
    assert unit.version_label == "recovery_day_v1" and unit.tiers is None and unit.wording is None
    assert unit_sha256(unit.model_dump(mode="json")) == SHA.findall(_text(UNIT))[0]


def test_v3_one_shot_is_admitted_and_resolves_for_score_jobs():
    from app.services.steps_binding import resolve_session_binding
    from steps_unit import envelope
    from test_scoring_unit_checks import flow, materials, run

    script = _text(ONE_SHOTS / "recovery-day-unit-v3.sql")
    [literal] = LITERAL.findall(script)
    [sha] = SHA.findall(script)
    [reference] = re.findall(r"next_binding CONSTANT jsonb := \$binding\$(.*?)\$binding\$;", script)
    unit = json.loads(literal)
    flow_config = {**flow(unit), "scoring_binding": json.loads(reference)}
    run(unit, flow_config, materials(unit))

    snapshot = envelope(flow_config, scoring_unit={**unit, "unit_sha256": sha})
    resolved = resolve_session_binding(snapshot)
    assert unit_pins(resolved) == V3_PINS
    rubric = json.loads(unit["files"][unit["rubric"]])
    for pin in (rubric["base"], rubric["description_contract"]["derive"]):
        assert resolved.rubric.receipts[f"{pin['file']}#document"] == pin["sha256"]


def test_the_unit_one_shot_targets_the_family_and_binding_of_the_switch():
    unit, switch, binding = _text(UNIT), _text(SWITCH), json.dumps(shipped_pins("study1"))
    assert TARGETS.findall(unit) == TARGETS.findall(switch)
    assert BINDING.findall(unit) == BINDING.findall(switch) == [binding]


@pytest.mark.parametrize("version", ["v2", "v3"])
def test_one_shot_contains_the_builder_units_and_release_guards(tmp_path, version):
    unit, printed = build_output(tmp_path, "recovery_day_" + version)
    previous = build.recovery_day_unit("recovery_day_v1")
    name = "recovery-day-unit-" + version
    assert unit_sha256(unit) == printed
    assert {path.name for path in ONE_SHOTS.glob(name + ".*")} == {name + ".sql", name + ".md"}
    assert (RUNBOOKS / (name + ".md")).stat().st_size <= 20_000
    script = _text(ONE_SHOTS / (name + ".sql"))
    assert LITERAL.findall(script) == [canonical(unit)]
    assert SHA.findall(script) == [printed]
    stored_previous = re.findall(r"previous_unit CONSTANT jsonb := \$previous\$(.*?)\$previous\$;", script, re.S)
    assert stored_previous == [canonical(previous)]
    assert "tf.scoring_config::jsonb = previous_unit" in script
    assert "SET LOCAL app.current_tenant_id" in script
    assert not (ONE_SHOTS / (name + "-data")).exists()
    assert "-- Post-check, read-only," in script
    if version == "v3":
        pins = unit_pins(compile_unit(unit["files"], unit["rubric"], unit["binding"]))
        [reference] = re.findall(r"next_binding CONSTANT jsonb := \$binding\$(.*?)\$binding\$;", script)
        assert json.loads(reference) == {"id": "study1", **{
            key: pins[key] for key in ("binding_sha256", "facts_sha256")}}


def test_v2_runbook_copies_v1_values_and_release_checks():
    runbook = _text(RUNBOOKS / "recovery-day-unit-v2.md")
    assert "Last verified: 2026-11-13" in runbook
    assert "release_fast_lane.sh schema-one-shot-recovery-day-unit-v2 <sha>" in runbook
    assert "data-pack/validate" in runbook
    assert "`recovery_day_v1 / recovery_day_v2`" in runbook
    assert "psql" not in runbook


def test_open_pairs_read_uses_the_builder_v3_literal():
    source = _text(ONE_SHOTS / "recovery-day-open-pairs-read.sql")
    unit = build.recovery_day_unit("recovery_day_v3")
    assert re.findall(r"\$v3\$(.*?)\$v3\$", source, re.S) == [canonical(unit)]


@pytest.mark.parametrize("version", ["v2", "v3"])
def test_sql_contains_no_psql_meta_command(version):
    script = _text(ONE_SHOTS / f"recovery-day-unit-{version}.sql")
    assert not any(line.lstrip().startswith("\\") for line in script.splitlines())


@pytest.mark.parametrize("version", ["v2", "v3"])
def test_preswap_step_precedes_the_family_swap(version):
    runbook = _text(RUNBOOKS / f"recovery-day-unit-{version}.md")
    step = re.search(r"(?m)^2\. Stop here .*", runbook)
    assert step is not None
    assert step.start() < runbook.index("schema-one-shot-recovery-day-unit-" + version)
    assert re.findall(r"(?m)^(\d+)\. ", runbook) == ["1", "2", "3", "4", "5", "6"]


def test_v3_runbook_uses_the_v2_sentences_and_v3_post_check():
    runbook = _text(RUNBOOKS / "recovery-day-unit-v3.md")
    assert "Last verified: 2026-11-15" in runbook
    assert "data-pack/validate" in runbook
    assert "scoring_config recovery_day_v1 1" in runbook
    assert "scoring_binding recovery_day_v1 1" in runbook
    assert "It also writes the v3 reference to `flow_config.scoring_binding` in the same UPDATE." in runbook
    assert "| e |" in runbook and "| f |" in runbook
    assert "on `recovery_day_v3` after its Task 1 launched on `recovery_day_v1` gets no" in runbook
    assert "label_after `recovery_day_v3` and `pins_equal` true" in runbook
    assert "both labels" not in runbook
