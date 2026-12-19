"""Protected fields at the real bundle-build and data-pack validation boundaries."""

import hashlib
import json
import re

import pytest
from fastapi import HTTPException
from scenario_bundle_fixtures import smoke_bundle, two_attempt_bundle
from test_scoring_unit_checks import text

from aiw_scoring.engine_api import compile_unit
from aiw_scoring.rubric import RubricError
from app.core.security import UserContext
from app.repositories.family_content import FamilyContent
from app.schemas.scoring_units import ScoringUnit
from app.services.data_pack_validation import DataPackValidationError, validate_data_pack
from app.services.scenario_bundle_builder import build_scenario_content
from app.services.scenario_bundle_rules import digest

USER = UserContext(role="staff", user_id="staff", organization_id="tenant_a", org_slug="tenant-a")
RUBRIC = "scenario/protected-rubric.json"


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def repin_overlay(unit, edit):
    binding = json.loads(unit["files"][unit["binding"]])
    path = binding["overlay"]["file"]
    overlay = json.loads(unit["files"][path])
    edit(overlay)
    unit["files"][path] = json.dumps(overlay)
    binding["overlay"]["sha256"] = sha(unit["files"][path])
    for row in binding["facts"]:
        sheet = json.loads(unit["files"][row["approved"]["file"]])
        for key, value in overlay[str(row["task"])].items():
            sheet.setdefault(key, value)
        row["effective_sha256"] = sha(json.dumps(sheet, sort_keys=True))
    unit["files"][unit["binding"]] = json.dumps(binding)


def protected_bundle(*, two_attempt=False):
    bundle = two_attempt_bundle() if two_attempt else smoke_bundle(published=False)
    unit = bundle["scoring"]
    rubric = json.loads(text(unit["rubric"].removeprefix("src/aiw_research/")))
    rubric["protected_match"] = "normalized_string"
    rubric.setdefault("exclude_items", []).extend(["des_3", "des_20"])
    unit["rubric"] = RUBRIC
    unit["files"][RUBRIC] = json.dumps(rubric)
    binding = json.loads(unit["files"][unit["binding"]])
    if two_attempt:
        overlay_path = "scenario/protected-overlay.json"
        unit["files"][overlay_path] = text(binding["overlay"]["file"].removeprefix("src/aiw_research/"))
        binding["overlay"]["file"] = overlay_path
    for row in binding["facts"]:
        path = row["approved"]["file"]
        sheet = json.loads(unit["files"][path])
        sheet.pop("must_not_share", None)
        unit["files"][path] = json.dumps(sheet)
        row["approved"]["sha256"] = sha(unit["files"][path])
    unit["files"][unit["binding"]] = json.dumps(binding)
    sheet = json.loads(unit["files"][binding["facts"][0]["approved"]["file"]])
    config = bundle["manifest"]["flow_config"]
    slot = next(iter(config["deliverable_roles"]))
    repin_overlay(
        unit,
        lambda overlay: overlay["1"].update(
            must_not_share=[
                dict(id="protected", markers=["TOKEN"], source_ids=[sheet["sources"][0]["id"]], deliverables=[slot])
            ]
        ),
    )
    resolved = compile_unit(unit["files"], unit["rubric"], unit["binding"])
    config["scoring_binding"] = dict(
        id=resolved.binding_id, binding_sha256=resolved.binding_sha256, facts_sha256=resolved.facts_sha256
    )
    return bundle


def build(bundle):
    return build_scenario_content(
        bundle, user=USER, version=1, bundle_digest=digest(bundle), refuse_unknown_flow_keys=True
    )


@pytest.mark.parametrize("boundary", ["bundle", "data_pack"])
@pytest.mark.parametrize(
    "bad,error",
    [
        (None, None),
        ("source_ids", "invalid_must_not_share_source_ids:task_1:must_not_share[0].source_ids"),
        ("markers", "invalid_must_not_share_markers"),
        ("deliverables", "scoring_must_not_share_deliverable_unknown:attempt_1:must_not_share[0].deliverables"),
        ("protected_match", "protected_match"),
    ],
)
def test_protected_fields_at_each_validation_boundary(boundary, bad, error):
    bundle = protected_bundle()
    built = build(bundle)
    unit = bundle["scoring"]
    if bad == "protected_match":
        rubric = json.loads(unit["files"][RUBRIC])
        rubric[bad] = "fuzzy"
        unit["files"][RUBRIC] = json.dumps(rubric)
    elif bad:
        value = [" \t\n"] if bad == "markers" else ["unknown"]
        repin_overlay(unit, lambda overlay: overlay["1"]["must_not_share"][0].update({bad: value}))
        bundle["manifest"]["flow_config"]["scoring_binding"]["binding_sha256"] = sha(unit["files"][unit["binding"]])
    built.family.scoring_unit = ScoringUnit.model_validate(unit)
    built.family.flow_config.scoring_binding.binding_sha256 = sha(unit["files"][unit["binding"]])

    def call():
        if boundary == "bundle":
            return build(bundle)
        content = FamilyContent(built.family, built.case, built.packs, {built.rubric.id: built.rubric_payload})
        return validate_data_pack(built.family, tenant_id=USER.tenant_id, content=content, catalog_quotes=True)

    if error:
        with pytest.raises((HTTPException, DataPackValidationError)) as caught:
            call()
        detail = str(caught.value.detail) if isinstance(caught.value, HTTPException) else str(caught.value)
        assert re.search(re.escape(error), detail), detail
    else:
        assert call()


@pytest.mark.parametrize("copies", [0, 1, 2])
def test_a_protected_source_needs_exactly_one_visible_workspace_match(copies):
    from test_scoring_unit_checks import derived, flow, materials, run

    unit = derived()
    config, groups = flow(unit), materials(unit)
    binding = json.loads(unit["files"][unit["binding"]])
    facts = json.loads(unit["files"][binding["facts"][0]["approved"]["file"]])
    facts["sources"][0]["title"] = facts["sources"][0]["title"].removeprefix("sources/")
    facts["must_not_share"] = [dict(id="protected", markers=["TOKEN"], source_ids=[facts["sources"][0]["id"]])]
    path = binding["facts"][0]["approved"]["file"]
    unit["files"][path] = json.dumps(facts)
    binding["facts"][0]["approved"]["sha256"] = sha(unit["files"][path])
    effective = {**json.loads(text("schemas/steps_v6/study1-facts-fields.json"))["1"], **facts}
    binding["facts"][0]["effective_sha256"] = sha(json.dumps(effective, sort_keys=True))
    unit["files"][unit["binding"]] = json.dumps(binding)
    config["scoring_binding"]["binding_sha256"] = sha(unit["files"][unit["binding"]])
    from test_scoring_unit_checks import pins

    config["scoring_binding"] = pins(unit)
    source = groups["attempt_1"][0]
    source["title"] = "sources/" + source["title"].removeprefix("sources/")
    if copies == 0:
        source["metadata"]["candidate_visible"] = False
    elif copies == 2:
        groups["attempt_1"].append(dict(source, id="source-copy"))
    from app.services.scoring_unit_checks import ScoringUnitError

    if copies == 1:
        run(unit, config, groups)
    else:
        with pytest.raises(
            ScoringUnitError,
            match=r"^scoring_protected_source_match_count:attempt_1:must_not_share\[0\].source_ids\[0\]$",
        ):
            run(unit, config, groups)


def test_a_deliverable_outside_this_attempt_fails_the_bundle_check():
    bundle = protected_bundle()
    config = bundle["manifest"]["flow_config"]
    config["deliverable_roles"]["unused_slot"] = "email"
    repin_overlay(
        bundle["scoring"], lambda overlay: overlay["1"]["must_not_share"][0].update(deliverables=["unused_slot"])
    )
    config["scoring_binding"]["binding_sha256"] = sha(bundle["scoring"]["files"][bundle["scoring"]["binding"]])
    with pytest.raises(HTTPException) as caught:
        build(bundle)
    assert "scoring_must_not_share_deliverable_unknown:attempt_1:must_not_share[0].deliverables" in str(
        caught.value.detail
    )


def check_protected_rows(boundary, rows, *, task=1, error=None):
    bundle = protected_bundle(two_attempt=task == 2)
    unit = bundle["scoring"]
    repin_overlay(unit, lambda overlay: overlay[str(task)].update(must_not_share=rows))
    bundle["manifest"]["flow_config"]["scoring_binding"]["binding_sha256"] = sha(unit["files"][unit["binding"]])

    def call():
        if boundary == "binding":
            return compile_unit(unit["files"], unit["rubric"], unit["binding"])
        return build(bundle)

    if error is None:
        assert call()
        return
    with pytest.raises(RubricError if boundary == "binding" else HTTPException) as caught:
        call()
    if boundary == "binding":
        assert str(caught.value) == error
    else:
        assert isinstance(caught.value, HTTPException)
        assert caught.value.status_code == 422
        assert f"scoring_unit_invalid:{error}" in str(caught.value.detail)


@pytest.mark.parametrize("boundary", ["binding", "bundle"])
@pytest.mark.parametrize(
    "task,index,key",
    [(1, 0, "source_id"), (1, 0, "deliverable"), (2, 1, "unknown_key")],
)
def test_unknown_protected_keys_are_located_at_binding_and_bundle(boundary, task, index, key):
    rows = [dict(id="prior", markers=["TOKEN"])] * index
    rows.append(dict(id="protected", markers=["TOKEN"], **{key: ["value"]}))
    check_protected_rows(
        boundary, rows, task=task,
        error=f"invalid_must_not_share_key:task_{task}:must_not_share[{index}].{key}",
    )


@pytest.mark.parametrize("boundary", ["binding", "bundle"])
@pytest.mark.parametrize("markers", ["SSN", {"a": "b"}, [], ["TOKEN", 7]])
def test_protected_markers_require_a_nonempty_string_list_with_a_location(boundary, markers):
    check_protected_rows(
        boundary,
        [dict(id="prior", markers=["TOKEN"]), dict(id="protected", markers=markers)],
        task=2, error="invalid_must_not_share_markers:task_2:must_not_share[1].markers",
    )


def test_a_nonobject_protected_row_is_a_located_bundle_refusal():
    check_protected_rows(
        "bundle", [dict(id="prior", markers=["TOKEN"]), "not an object"],
        task=2, error="invalid_facts_must_not_share:task_2:must_not_share[1]",
    )


@pytest.mark.parametrize("boundary", ["binding", "bundle"])
@pytest.mark.parametrize("field", ["source_ids", "deliverables"])
@pytest.mark.parametrize("present", [True, False], ids=["empty", "absent"])
def test_protected_optional_lists_refuse_empty_and_allow_absence(boundary, field, present):
    entry = dict(id="protected", markers=["TOKEN"])
    if present:
        entry[field] = []
    check_protected_rows(
        boundary, [entry],
        error=f"invalid_must_not_share_{field}:task_1:must_not_share[0].{field}" if present else None,
    )
