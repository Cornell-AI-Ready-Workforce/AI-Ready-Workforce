"""Direct checks of rubric, evidence and comparison helpers (L525 move).

Tests in the private research repository needed lab code or reached these helpers only
through load_rubric and scoring. Synthetic cases and the package rubric only.
"""

from copy import deepcopy

import pytest
from evidence_corpus import TOKEN, base_case, finish

from aiw_scoring.equivalence_diff import Vocabulary, differences, mismatch_rows, safe_value
from aiw_scoring.evidence import derive_evidence
from aiw_scoring.evidence_corrections import correct_evidence
from aiw_scoring.evidence_markers import marker_field, row_policies
from aiw_scoring.evidence_primitives import all_citations, hand_edit, issue_chain
from aiw_scoring.rubric import DIMENSIONS, RubricError, load_rubric
from aiw_scoring.rubric_checks import check_level_bands
from aiw_scoring.rubric_contract_checks import check_consumers
from aiw_scoring.rubric_derivation import thaw
from aiw_scoring.rubric_generation import active, generation_plan, selected_bytes
from aiw_scoring.rubric_schemas import generate_schemas, wire_schema


@pytest.fixture(scope="module")
def spec():
    return load_rubric()


@pytest.fixture
def case():
    case = base_case(False)
    case["answers"]["diligence"]["dil_hand_edits"] = [dict(act="R3", effect="neither", tie=None)]
    return finish(case, "direct", (), False)


def test_generation_plan_activation_and_byte_ranges(spec):
    plan = generation_plan(spec)
    assert sorted(row["dimension"] for row in plan["dimensions"]) == sorted(DIMENSIONS)
    assert active("always", {}) and not active("must_not_share", {"must_not_share": []})
    assert active("must_not_share", {"must_not_share": [{}]})
    with pytest.raises(RubricError, match="^generation_activation_requires_list$"):
        active("must_not_share", {"must_not_share": "synthetic"})
    template = next(iter(spec.templates))
    first = spec.templates[template][:1]
    assert selected_bytes(spec, dict(template=template, range=[0, 1])) == first
    with pytest.raises(RubricError, match="^generation_reference_missing$"):
        selected_bytes(spec, dict(template="synthetic-missing", range=[0, 1]))
    with pytest.raises(RubricError, match="^generation_range_invalid$"):
        selected_bytes(spec, dict(template=template, range=[1, 1]))


def test_generated_schemas_add_conditional_fields_only_when_active(spec, case):
    facts = case["facts"]
    off = generate_schemas(spec, dict(facts, must_not_share=[]))
    on = generate_schemas(spec, dict(facts, must_not_share=[dict(id="p", markers=[TOKEN])]))
    assert set(off) == set(on) == set(DIMENSIONS)
    added = {d: set(on[d]["properties"]) - set(off[d]["properties"]) for d in DIMENSIONS}
    assert any(added.values())
    assert wire_schema({"type": "object", "x-note": "local"}) == {"type": "object"}


def test_level_bands_rise_from_an_all_zero_first_band():
    rows = [(0, 0, 0), (1, 0, 0), (2, 1, 0), (3, 2, 1), (4, 3, 2)]
    bands = [
        dict(level=n, min_yes=y, min_medium_or_hard=m, min_hard=h)
        for n, (y, m, h) in enumerate(rows, 1)
    ]
    check_level_bands(dict(rule="L521", bands=bands))
    bad = deepcopy(bands)
    bad[1]["min_medium_or_hard"] = 2
    with pytest.raises(RubricError, match="^invalid_level_bands$"):
        check_level_bands(dict(rule="L521", bands=bad))


def test_consumer_checks_accept_the_package_rubric_and_refuse_bad_history(spec):
    data, policies = thaw(spec.specification), thaw(spec.policies)
    check_consumers(data, policies, spec.templates, thaw(spec.historical_tiers))
    with pytest.raises(RubricError, match="^invalid_historical_tiers$"):
        check_consumers(data, policies, spec.templates, {})


@pytest.mark.parametrize("dimension", DIMENSIONS)
def test_evidence_derivation_leaves_the_answer_unchanged(spec, case, dimension):
    answer, facts, context = case["answers"][dimension], case["facts"], case["context"]
    before = deepcopy(answer)
    corrected, record = correct_evidence(spec, dimension, answer, facts, context)
    assert corrected is not answer and isinstance(record, dict)
    evidence = derive_evidence(spec, dimension, answer, facts, context)
    assert answer == before
    assert evidence["cannot_assess"] == evidence["joined_answer"][marker_field(spec)]
    policies = spec.policies["unknown_policies"].values()
    assert all(policy in policies for _, policy in row_policies(spec, dimension, facts).values())


def test_evidence_primitives():
    answer = dict(acts=["M1"], closed_by="open", note="M9", basis="R2", nested=[dict(ref="A1")])
    assert all_citations(answer) == ["A1", "M1", "R2"]
    assert hand_edit([dict(effect="improves")]) is True
    assert hand_edit([dict(effect="improves"), dict(effect="adds_error")]) is False
    issues = [dict(closed_by="R1"), dict(closed_by="open")]
    assert issue_chain(issues, "all_closed_nonempty") == (False, issues)
    assert issue_chain(issues, "any_closed") == (True, issues[:1])


def test_mismatch_rows_keep_order_visible_and_hide_free_text():
    assert list(differences({"a": 1, "b": 2}, {"b": 2, "a": 1})) == [
        (("$keys",), ["a", "b"], ["b", "a"])
    ]
    names = Vocabulary(paths=frozenset({"answer", "note"}), values=frozenset({"yes"}))
    assert safe_value("des_1", names) == (True, "des_1")
    assert safe_value("synthetic free text", names) == (False, None)
    left, right = {"note": "M1", "answer": "yes"}, {"note": "M2", "answer": 1}
    rows = list(mismatch_rows("c1", left, right, names))
    assert rows == [
        dict(cell_id="c1", field_path=["note"]),
        dict(cell_id="c1", field_path=["answer"], legacy="yes", engine=1),
    ]
