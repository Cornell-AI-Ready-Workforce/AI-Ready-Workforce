"""The new Recovery Day unit freezes its engine and preserves the Task 1 boundary."""

from types import SimpleNamespace

import pytest
from aiw_scoring.engine_api import compile_unit, unit_pins, unit_sha256

from app.schemas.score_protocols import StepsPins, StepsSessionRecord
from app.schemas.scoring_units import ScoringUnit
from app.services import assessment_runs, scoring_unit_checks, steps_checkpoint_binding, steps_scoring
from app.services.steps_binding import RECOVERY_DAY_PINS
from scripts.build_recovery_day_unit import main, recovery_day_unit


def resolved(unit):
    return compile_unit(unit['files'], unit['rubric'], unit['binding'])


def test_v3_builder_label_and_pin_admission(tmp_path, capsys):
    unit = recovery_day_unit()
    assert unit == recovery_day_unit('recovery_day_v3')
    spec = resolved(unit)
    assert spec.rubric.specification['revision'] == 'draft_15'
    assert unit_pins(spec) == RECOVERY_DAY_PINS['recovery_day_v3']()
    checked = ScoringUnit.model_validate(unit)
    assert scoring_unit_checks._rubric(checked) == []
    scoring_unit_checks._compiled(checked, spec)
    assert scoring_unit_checks._wording(checked, spec, []) is None
    from test_scoring_unit_checks import flow, materials, run

    run(unit, flow(unit), materials(unit))
    with pytest.raises(scoring_unit_checks.ScoringUnitError, match='scoring_version_label_invalid'):
        scoring_unit_checks._compiled(ScoringUnit.model_validate(
            {**recovery_day_unit('recovery_day_v1'), 'version_label': 'recovery_day_v3'}), resolved(recovery_day_unit('recovery_day_v1')))
    (tmp_path / 'manifest.yaml').write_text('schema_version: 1\n')
    main([str(tmp_path)])
    assert capsys.readouterr().out.strip() == unit_sha256(unit)
    for path, text in unit['files'].items():
        assert (tmp_path / 'scoring' / path).read_bytes() == text.encode()


@pytest.mark.parametrize('label', ['recovery_day_v1', 'recovery_day_v2'])
def test_v3_task2_refuses_a_prior_engine_before_calls(monkeypatch, label):
    unit = recovery_day_unit('recovery_day_v3')
    spec = resolved(unit)
    prior = StepsSessionRecord.model_construct(pins=StepsPins(**unit_pins(resolved(recovery_day_unit(label))),
        engine_sha='42ed84943', model_route='test', reasoning_effort='high'))
    monkeypatch.setattr(steps_scoring, 'steps_engine_sha', lambda: 'test')
    monkeypatch.setattr(steps_scoring, 'resolve_session_binding', lambda _: spec)
    monkeypatch.setattr(steps_scoring, 'session_version_label', lambda _: 'recovery_day_v3')
    # Wording ships in C5. This boundary test supplies presence only and renders nothing.
    ids = {step for step in steps_scoring.step_tiers(spec.rubric)}
    monkeypatch.setattr(steps_scoring, 'unit_wording', lambda _: None)
    monkeypatch.setattr(steps_scoring, 'steps_wording', lambda _, *, library_questions, library_phrases: SimpleNamespace(
        questions=dict.fromkeys(ids), phrases=dict.fromkeys(ids)))
    monkeypatch.setattr(steps_scoring, 'steps_packet_inputs', lambda **_: (
        SimpleNamespace(task=2), None))
    monkeypatch.setattr(steps_checkpoint_binding, 'clip_event_records', lambda records, task1, _: (records, task1))
    monkeypatch.setattr(assessment_runs, '_steps_prior_record', lambda _: prior)

    def forbidden(**kwargs):
        pytest.fail('transport opened before the Task 1 boundary check')

    monkeypatch.setattr(steps_scoring, 'open_steps_transport', forbidden)
    inputs = SimpleNamespace(session=SimpleNamespace(id='synthetic', instrument_snapshot={}, policy={}),
                             event_boundaries={})
    with pytest.raises(ValueError, match='^steps_task1_rubric_mismatch$'):
        steps_scoring.score_steps(SimpleNamespace(tenant_id='test'), inputs, 'test')
