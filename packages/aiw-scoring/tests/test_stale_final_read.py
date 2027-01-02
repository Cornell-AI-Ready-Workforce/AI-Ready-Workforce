"""Synthetic records traverse the shipped packet, evidence, level and card paths."""

import json
from dataclasses import replace
from importlib.resources import files
from uuid import UUID

import pytest
from draft7_fixture import empty
from test_engine_packet import A1, event, records
from test_engine_score import snapshot_rows

from aiw_scoring.cards_b_data import card_steps
from aiw_scoring.cards_b_select import PAGE_ORDER, pick_did_well, pick_next_step
from aiw_scoring.engine_final_reads import final_reads
from aiw_scoring.engine_score import check_facts, derive_cell, facts_overlay, prepare_session
from aiw_scoring.score_versions_pins import SHEETS, package_draft15


@pytest.fixture(scope="module")
def unit():
    rubric = package_draft15().rubric
    facts = json.loads(files("aiw_scoring").joinpath(SHEETS[1]).read_bytes())
    return rubric, facts


def revision(n):
    return str(UUID(int=0x100 + n))


def session(readings, *, edit=False, second=False):
    rows = snapshot_rows()[A1]
    events = rows["events"]
    submit = events[-1]
    events[:] = [e for e in events if e["stream_position"] < 12]
    if edit:
        events.append(
            event(A1, 14, "artifact_revision_saved", "candidate", revision_id=revision(3))
        )
    else:
        rows["artifact_revisions"].pop()
        submit["payload"]["workspace_deliverables"][0]["revision_id"] = revision(2)
    if second:
        rows["sessions"][0]["policy"]["cowork_brief"]["deliverables"].append(
            dict(key="extra", label="Extra")
        )
        rows["artifacts"].append(dict(rows["artifacts"][-1], artifact_id="extra", title="extra.md"))
        rows["artifact_revisions"].append(
            dict(
                rows["artifact_revisions"][2],
                artifact_id="extra",
                revision_id=revision(4),
                revision_number=1,
                parent_revision_id=None,
            )
        )
        change = next(e for e in events if e["event_type"] == "changeset_applied")
        change["payload"]["revisions"].insert(0, dict(artifact_id="extra", revision_id=revision(4)))
        submit["payload"]["workspace_deliverables"].append(
            dict(deliverable_key="extra", artifact_id="extra", revision_id=revision(4))
        )
    for at, mode, n in readings:
        target = "extra" if n == 4 else "src" if n == 0 else "plan"
        payload = dict(artifact_id=target)
        if n is not None:
            payload["revision_id"] = revision(n)
        if mode in ("assistant_update", "candidate"):
            events.append(
                event(
                    A1,
                    at,
                    "workspace_artifact_opened",
                    "candidate",
                    **payload,
                    trigger=mode,
                    title=target + ".md",
                )
            )
        else:
            events.append(
                event(A1, at, "workspace_artifact_viewed", "candidate", **payload, view_mode=mode)
            )
    events.append(submit)
    return records(A1, rows)


def prepare(unit, data):
    spec, facts = unit
    effective = check_facts(spec, 1, facts, facts_overlay(spec.binding))
    prepared = prepare_session(data, rubric=spec, effective=effective, dimension_order=PAGE_ORDER)
    return prepared, effective


def result(unit, data):
    spec, _ = unit
    prepared, effective = prepare(unit, data)
    answer = empty("diligence")
    answer["dil_hand_edits"] = [
        dict(act=e["id"], effect="neither", tie=None)
        for e in prepared.parsed["trace"]
        if e["kind"] == "person_edit"
    ]
    cell = derive_cell(spec, "diligence", answer, effective, prepared.context)
    steps = card_steps(cell, spec.tiers)
    return prepared, cell, pick_did_well(steps), pick_next_step(steps, any_time=False)


@pytest.mark.parametrize("mode", ["history", "preview", "source", "candidate"])
@pytest.mark.parametrize("n", [1, 2])
def test_access_requires_a_nonstale_revision(unit, mode, n):
    data = session([(12, mode, n)])
    p, c, praise, tip = result(unit, data)
    view = next(e for e in p.parsed["trace"] if e["kind"] in ("viewed", "opened"))
    assert view["label"].endswith(f", showing R{n}")
    code = p.context["code_facts"]
    assert code["last_ai_acts"]["Plan"] == "R2"
    assert code["reads_after"]["Plan"] == ([view["id"]] if n == 2 else [])
    assert c["item_statuses"]["dil_6"] == c["item_statuses"]["dil_7"] == ("yes" if n == 2 else "no")
    assert bool(praise) == (n == 2)
    assert c["level"] == (2 if n == 2 else 1)
    assert tip == ("dil_1" if n == 2 else "dil_6")
    spec, facts = unit
    kinds = ["opened" if mode == "candidate" else "viewed"]
    assert final_reads(data, facts=facts, rubric=spec) == {revision(2): kinds if n == 2 else []}


@pytest.mark.parametrize("n", [None, 99])
def test_unknown_shown_revision_keeps_existing_read_and_missing_marker(unit, n):
    p, c, _, _ = result(unit, session([(12, "history", n)]))
    assert any(", MISSING:" in e["label"] for e in p.parsed["trace"])
    assert p.context["code_facts"]["reads_after"]["Plan"]
    assert c["item_statuses"]["dil_6"] == "yes"


@pytest.mark.parametrize(
    "reading",
    [(0.5, "history", 1), (601, "preview", 2), (12, "preview", 0), (12, "assistant_update", 2)],
)
def test_read_outside_window_or_source_document_does_not_count(unit, reading):
    p, c, _, _ = result(unit, session([reading]))
    assert not p.context["code_facts"]["reads_after"]["Plan"]
    assert c["item_statuses"]["dil_6"] == "no"


def test_mixed_access_keeps_real_references_and_separate_file_cutoffs(unit):
    p, c, _, _ = result(
        unit, session([(12, "history", 1), (13, "source", 4), (14, "preview", 2)], second=True)
    )
    code = p.context["code_facts"]
    assert code["reads_after"] == {"Plan": ["F3"], "Extra": ["F2"]}
    assert c["item_statuses"]["dil_7"] == "yes"


def test_post_ai_edit_preserves_read_even_if_submitted_revision_differs(unit):
    p, c, _, _ = result(unit, session([(12, "preview", 2), (15, "history", 1)], edit=True))
    code = p.context["code_facts"]
    assert code["reads_after"]["Plan"] == ["F1", "R3"]
    assert code["edits_after_ai"]["Plan"] == ["R3"]
    assert c["item_statuses"]["dil_6"] == "yes"


def add_ai_change(data, at, parent):
    data.artifact_revisions.append(
        dict(
            data.artifact_revisions[2],
            revision_id=revision(5),
            revision_number=parent + 1,
            parent_revision_id=revision(parent),
        )
    )
    data.changesets.append(dict(data.changesets[0], changeset_id="c2"))
    data.events.append(
        event(
            A1,
            at,
            "changeset_applied",
            changeset_id="c2",
            status="applied",
            revisions=[dict(artifact_id="plan", revision_id=revision(5))],
        )
    )
    submit = next(e for e in data.events if e["event_type"] == "session_submitted")
    submit["payload"]["workspace_deliverables"][0]["revision_id"] = revision(5)


def test_old_ai_version_does_not_count_after_a_new_ai_change(unit):
    data = session([(12, "history", 2)])
    add_ai_change(data, 11.5, 2)
    p, c, _, _ = result(unit, data)
    assert p.context["code_facts"]["last_ai_acts"]["Plan"] == "R3"
    assert c["item_statuses"]["dil_6"] == "no"


def test_absent_suffix_and_unresolved_references_retain_prior_behavior(unit):
    from aiw_scoring.evidence_context import build_code_facts

    spec, facts = unit
    p, _, _, _ = result(unit, session([(12, "history", 1)], second=True))
    view = next(e for e in p.parsed["trace"] if e["kind"] == "viewed")
    label = view["label"].split(", showing ")[0]
    for suffix in ("", ", showing R999", ", showing R2"):
        # R2 belongs to the other file and cannot prove this file's revision.
        view["label"] = label + suffix
        code = build_code_facts(spec, p.parsed, facts)
        assert code["reads_after"]["Plan"] == [view["id"]]


def test_stale_access_does_not_turn_incomplete_history_into_a_miss(unit):
    data = session([(12, "history", 1)], edit=True)
    data.events[:] = [e for e in data.events if e["event_type"] != "artifact_revision_saved"]
    p, c, _, _ = result(unit, data)
    assert p.context["code_facts"]["diligence_unknown_reasons"] == ["missing_edit_events"]
    assert c["item_statuses"]["dil_6"] == c["item_statuses"]["dil_7"] == "cannot_assess"


def test_before_policy_keeps_a_view_of_the_starting_revision(unit):
    spec, facts = unit
    filters = dict(spec.policies["filters"])
    filters["final_read"] = dict(filters["final_read"], side="before")
    before = replace(spec, policies=dict(spec.policies, filters=filters))
    p, _ = prepare((before, facts), session([(7.5, "history", 1)]))
    assert p.context["code_facts"]["reads_after"]["Plan"] == ["F1"]


@pytest.mark.parametrize("kind", ["person_edit", "person_restore"])
@pytest.mark.parametrize("later_ai", [False, True])
def test_view_of_person_revision_uses_its_own_position(unit, kind, later_ai):
    data = session([(16, "history", 3)], edit=True)
    if kind == "person_restore":
        restored = data.artifact_revisions[3]
        restored.update(
            creation_reason="candidate_restore", content=data.artifact_revisions[1]["content"]
        )
        save = next(e for e in data.events if e["event_type"] == "artifact_revision_saved")
        save["event_type"] = "artifact_revision_restored"
        save["payload"].update(artifact_id="plan", restored_from_revision_id=revision(1))
    if later_ai:
        add_ai_change(data, 15, 3)
    p, _ = prepare(unit, data)
    trace = p.parsed["trace"]
    person = next(e for e in trace if e["kind"] == kind)
    view = next(e for e in trace if e["kind"] == "viewed")
    assert person["id"] == "R3"
    assert view["label"].endswith(", showing R3")
    revisions = [e["id"] for e in trace if e["kind"] in ("ai_revision", kind, "viewed")]
    assert revisions == (["R2", "R3", "R4", "F1"] if later_ai else ["R2", "R3", "F1"])
    assert p.context["code_facts"]["reads_after"]["Plan"] == ([] if later_ai else ["R3", "F1"])
