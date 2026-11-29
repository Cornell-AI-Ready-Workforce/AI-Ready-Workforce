"""Supplied tier tables and default pending tiers use distinct legacy contracts."""

from dataclasses import replace

from evidence_corpus import base_case, finish
from tier_corpus import calibration, outcome

from aiw_scoring import draft11_tiers as legacy
from aiw_scoring.rubric import load_rubric
from aiw_scoring.scoring import derive_score
from aiw_scoring.step_join_v6 import derive_v6


def test_default_stage_a_pending_result_matches_legacy(tmp_path, monkeypatch):
    spec = load_rubric()
    rows, _, _ = calibration(n=1)
    path = tmp_path / "stage-a.json"
    legacy.freeze_tiers(path, rows)
    load = legacy.load_frozen_tiers
    spec = replace(spec, tiers=load(path, allow_pending=True))
    monkeypatch.setattr(legacy, "load_frozen_tiers", lambda _, **kwargs: load(path, **kwargs))
    case = finish(base_case(False), "default-pending", (), False)
    data, facts, context = case["answers"]["description"], case["facts"], case["context"]
    assert outcome(lambda: derive_score(spec, "description", data, facts, context)) == outcome(
        lambda: derive_v6("description", data, facts, 2, context, scorer="draft_11")
    )
