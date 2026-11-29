"""Loaded calibration and source contracts must reach their runtime consumers."""

import json

import pytest
from evidence_corpus import base_case, finish
from rubric_fixture import inline_document, pin_file, repin, write_document
from tier_corpus import outcome

from aiw_scoring import tiers
from aiw_scoring.evidence_admission import membership_errors
from aiw_scoring.evidence_validation import validate_evidence
from aiw_scoring.rubric import load_rubric
from aiw_scoring.tier_levels import tiers_from_shares as legacy_shares


def test_override_without_measured_share_matches_legacy():
    spec = load_rubric()
    starting = {key: dict(value) for key, value in spec.tiers.items()}
    starting["des_3"]["tier"] = "hard"
    override = {"des_3": "easy"}
    assert outcome(
        lambda: tiers.tiers_from_shares(spec, {}, override, starting=starting)
    ) == outcome(lambda: legacy_shares({}, override, starting_tiers=starting))
    assert tiers.tiers_from_shares(spec, {}, override, starting=starting)["des_3"]["tier"] == "easy"


@pytest.mark.parametrize("changed", ["membership", "wire"])
def test_unlisted_source_phase_still_checks_admission(tmp_path, changed):
    document = inline_document()
    template = next(row for row in document["templates"] if row["id"] == "shared_v1")
    policies = json.loads(pin_file(template["pin"]["file"]).read_bytes())
    if changed == "membership":
        policies["source_profiles"]["faults_material_gaps_ai"]["membership"] = "open_choices"
    else:
        policies["source_profiles"]["requests_none_person"]["wire"] = "act_rows"
        policies["source_profiles"]["faults_material_gaps_ai"]["wire"] = "act_rows"
    repin(tmp_path, template["pin"], json.dumps(policies).encode())
    spec = load_rubric(write_document(tmp_path, document), root=tmp_path)
    case = finish(base_case(False), "phase-fallback", (), False)
    data = case["answers"]["description"]
    if changed == "membership":
        data["des_material_gaps"] = [dict(id="bogus", acts=["A0"])]
        expected = [dict(field="des_material_gaps.0.id", error="unknown_item_id")]
    else:
        data["des_abusive"] = ["A0"]
        data["des_material_gaps"] = [dict(id="gap", acts=["M0"])]
        data["des_requests"] = [dict(act="A0", targeted=True)]
        expected = [
            dict(field="des_abusive.0", error="person_act_kind"),
            dict(field="des_material_gaps.0.acts", error="material_gap_act_kind"),
            dict(field="des_requests.0.act", error="person_act_kind"),
        ]
    _, actual = validate_evidence(spec, "description", data, case["facts"], case["context"])
    assert json.dumps(actual) == json.dumps(expected)


def test_historical_tiers_uses_the_verified_compiled_table(tmp_path):
    document = inline_document()
    pin = document["migrations"]["historical_tiers"]
    historical = json.loads(pin_file(pin["file"]).read_bytes())
    historical["des_1"]["tier"] = "hard"
    document["calibration"]["initial_tiers"]["des_1"]["tier"] = "hard"
    repin(tmp_path, pin, json.dumps(historical).encode())
    spec = load_rubric(write_document(tmp_path, document), root=tmp_path)
    # Already compiled references are immutable even if their original file disappears.
    (tmp_path / pin["file"]).unlink()
    assert json.dumps(tiers.historical_tiers(spec)) == json.dumps(historical)
    obtained = tiers.historical_tiers(spec)
    obtained["des_1"]["tier"] = "easy"
    assert tiers.starting_tiers(spec)["des_1"]["tier"] == "hard"


def test_unlisted_membership_sources_follow_listed_phase_in_declaration_order():
    sources = {
        "first_unlisted": dict(dimension="description", membership="open_choices", unique=False),
        "listed": dict(dimension="description", membership="material_gaps", unique=False),
        "last_unlisted": dict(dimension="description", membership="must_not_share", unique=False),
    }
    data = {field: [dict(id="missing")] for field in sources}
    facts = dict(open_choices=[], material_gaps=[], must_not_share=[])
    expected = [
        dict(field="listed.0.id", error="unknown_item_id"),
        dict(field="first_unlisted.0.id", error="unknown_item_id"),
        dict(field="last_unlisted.0.id", error="unknown_item_id"),
    ]
    assert json.dumps(membership_errors(sources, data, facts)) == json.dumps(expected)
