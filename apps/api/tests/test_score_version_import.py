"""Operator score-version import: each refusal code, idempotency, the dry run and the body checks."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from aiw_scoring.engine_api import entry_sha256, version_pins
from sqlalchemy import select

import steps_unit
from app.db.session import SessionLocal
from app.models.entities import ScoreResultModel, ScoreRunModel
from app.models.sessions import SessionModel
from app.repositories.runtime import scoring_repository
from app.schemas.score_protocols import StepsSessionRecord
from app.schemas.score_versions import ScoreVersionImportRefusedResponse
from app.services.research_exports import _score_record
from app.services.org_directory import ensure_organization
from retired_rows import LEGACY, MOVES
from helpers import ensure_session
from scripts.build_recovery_day_unit import recovery_day_unit
from test_cohort_report import _seed_invitation
from test_score_protocols import ENGINE_SHA, LEVELS, SHA, dimension

TENANT = "tenant_a"
ORDER = ["delegation", "description", "diligence", "discernment"]
ROUTE = "nto.gemini-4-argon"


@pytest.fixture(autouse=True)
def registered_tenant():
    ensure_organization(TENANT, slug="tenant-a", name="Tenant A")


def frozen_unit(label):
    """A frozen scoring unit with its unit_sha256; the import reads only its label."""
    return steps_unit.with_sha(
        {"version_label": label, "rubric": "scenario/rubric.json", "binding": "scenario/binding.json", "files": {}}
    )


def served_session(
    *, task=1, protocol=MOVES, current=True, preview=False, participant=True, participant_preview=False, unit=None
):
    """A non-preview session with a served run; returns (session_id, family_id). unit freezes a scoring unit."""
    session_id = ensure_session(uuid4(), tenant_id=TENANT, status="scored")
    with SessionLocal() as db:
        session = db.get(SessionModel, session_id)
        session.is_preview = preview
        if unit is not None:
            session.instrument_snapshot = {**session.instrument_snapshot, "scoring_unit": unit}
        family_id = session.task_family_id
        run_id = str(uuid4())
        db.add(
            ScoreRunModel(
                id=run_id,
                tenant_id=TENANT,
                session_id=session_id,
                scorer_version="1.11.0",
                rubric_record_id="served-rubric",
                rubric_version="moves",
                status="completed",
                is_current=current,
                assessment_template_id="template-1",
            )
        )
        db.flush()
        db.add(
            ScoreResultModel(
                id=str(uuid4()),
                tenant_id=TENANT,
                session_id=session_id,
                score_run_id=run_id,
                objective_metrics={},
                dimension_scores={},
                scoring_protocol=protocol,
                confidence=0.0,
                needs_human_review=False,
                scorer_version="1.11.0",
                rubric_version="moves",
                task_family_version="2.0.0",
                model_id="m",
                llm_traces=[],
                dimension_evidence={},
                trigger_codes=[],
                trigger_impacts=[],
            )
        )
        db.commit()
    if participant:
        _seed_invitation(
            task_family_id=family_id, session_id=session_id, attempt_index=task, is_preview=participant_preview
        )
    return session_id, family_id


def entry(session_id, *, task=1, **changes):
    cannot_assess = [{"item": "des_2", "reason": "absent_record", "ref": "turn 3", "note": "free text"}]
    body = {
        "session_id": str(session_id),
        "task": task,
        "order_rule": "hash",
        "dimension_order": ORDER,
        "packet_sha256": SHA,
        "dimensions": {name: dimension(cannot_assess=cannot_assess) for name in ORDER},
        **changes,
    }
    return {**body, "entry_sha256": entry_sha256(body)}


def bundle(sessions, family_ids, **changes):
    pins = {
        **version_pins(),
        "engine_sha": ENGINE_SHA,
        "model_route": ROUTE,
        "reasoning_effort": "high",
    }
    return {
        "format": "aiw-score-versions/1",
        "version_label": "recovery_day_v1",
        "source": "lab_import",
        "lab_run_id": "lab-run-1",
        "pins": pins,
        "family_ids": [str(f) for f in family_ids],
        "sessions": sessions,
        **changes,
    }


def post(client, headers, body, *, dry_run=False, tenant=TENANT):
    return client.post(
        f"/v1/operator/organizations/{tenant}/score-versions/import",
        params={"dry_run": dry_run},
        json=body,
        headers=headers,
    )


def runs(session_id):
    with SessionLocal() as db:
        return db.scalars(
            select(ScoreRunModel)
            .where(ScoreRunModel.session_id == session_id)
            .order_by(ScoreRunModel.is_current.desc())
        ).all()


def outcome(response):
    body = response.json()
    return body["counts"], [(row["outcome"], row["code"]) for row in body["sessions"]]


def test_import_stores_a_version_that_is_never_current_and_is_idempotent(client, operator_headers):
    session_id, family_id = served_session()
    chunk = bundle([entry(session_id)], [family_id])
    dry = post(client, operator_headers, chunk, dry_run=True)
    assert dry.status_code == 200, dry.text
    assert outcome(dry) == ({"new": 1, "unchanged": 0, "conflict": 0, "refused": 0}, [("new", None)])
    assert len(runs(session_id)) == 1

    first = post(client, operator_headers, chunk)
    assert first.status_code == 200, first.text
    assert first.json()["dry_run"] is False and first.json()["counts"]["new"] == 1
    served, version = runs(session_id)
    assert (served.is_current, served.status, served.mode) == (True, "completed", "live")
    assert (version.is_current, version.status, version.mode) == (False, "completed", "lab_import")
    assert (version.scorer_version, version.rubric_version, version.model_id_served) == (
        ENGINE_SHA,
        "recovery_day_v1",
        ROUTE,
    )
    assert (version.rubric_record_id, version.assessment_template_id) == ("served-rubric", "template-1")
    with SessionLocal() as db:
        row = db.scalars(select(ScoreResultModel).where(ScoreResultModel.score_run_id == version.id)).one()
    assert (row.scoring_protocol, row.llm_traces, row.confidence, row.needs_human_review) == (
        "steps_v1",
        [],
        0.0,
        False,
    )
    assert row.dimension_scores == {name: 0.6 for name in ORDER}
    assert (row.overall_score, row.task_family_version) == (0.6, "2.0.0")
    record = row.session_record
    assert {"session_id", "task"}.isdisjoint(record) and record["lab_run_id"] == "lab-run-1"
    assert record["entry_sha256"] == chunk["sessions"][0]["entry_sha256"]
    assert record["dimensions"]["delegation"]["cannot_assess"] == [{"item": "des_2", "reason": "absent_record"}]

    again = post(client, operator_headers, chunk)
    assert again.status_code == 200, again.text
    assert outcome(again)[1] == [("unchanged", None)]
    changed = bundle([entry(session_id, order_rule="cohort_rotation")], [family_id])
    assert outcome(post(client, operator_headers, changed, dry_run=True))[1] == [("conflict", "score_version_conflict")]
    refused = post(client, operator_headers, changed)
    assert refused.status_code == 409, refused.text
    assert refused.json()["error_code"] == "score_version_import_refused"
    assert set(refused.json()) <= set(ScoreVersionImportRefusedResponse.model_fields)
    ScoreVersionImportRefusedResponse.model_validate(refused.json())
    assert refused.json()["counts"]["conflict"] == 1
    assert len(runs(session_id)) == 2


ENTRY_REFUSALS = [
    ("score_version_entry_invalid", {}, lambda sid: {**entry(sid), "extra": 1}),
    ("score_version_entry_invalid", {}, lambda sid: entry(sid, task=0)),
    ("score_version_entry_invalid", {}, lambda sid: entry(sid, task="1")),
    ("score_version_entry_invalid", {}, lambda sid: entry(sid, order_rule="random")),
    ("steps_record_dimensions_invalid", {}, lambda sid: entry(sid, dimension_order=ORDER[:3])),
    # L760: a record may hold a unit's subset, but a lab import holds only four-dimension entries, as on main.
    (
        "steps_record_dimensions_invalid",
        {},
        lambda sid: entry(sid, dimension_order=ORDER[:3], dimensions={name: dimension() for name in ORDER[:3]}),
    ),
    (
        "steps_record_counts_invalid",
        {},
        lambda sid: entry(sid, dimensions={name: dimension(hard=3, medium_or_hard=2) for name in ORDER}),
    ),
    (
        "score_version_entry_invalid",
        {},
        lambda sid: entry(sid, dimensions={name: dimension(level=6) for name in ORDER}),
    ),
    ("score_version_entry_sha256_mismatch", {}, lambda sid: {**entry(sid), "entry_sha256": "0" * 64}),
    ("score_version_session_not_found", {}, lambda sid: entry(uuid4())),
    ("score_version_session_preview", {"preview": True}, entry),
    ("score_version_session_preview", {"participant_preview": True}, entry),
    ("score_version_task_mismatch", {"task": 2}, entry),
    ("score_version_task_mismatch", {"participant": False}, entry),
    ("score_version_served_run_missing", {"current": False}, entry),
    ("score_version_served_run_missing", {"protocol": LEGACY}, entry),
    # L537: lab imports stay Study 1 only; a unit that the scorer cannot read refuses with the scorer's code.
    ("score_version_scenario_unsupported", {"unit": frozen_unit(steps_unit.LABEL)}, entry),
    ("scoring_version_label_invalid", {"unit": frozen_unit("draft_13")}, entry),
    (
        "session_instrument_snapshot_integrity_mismatch:scoring_unit",
        {"unit": {**frozen_unit(steps_unit.LABEL), "version_label": "recovery_day_v1"}},
        entry,
    ),
]


@pytest.mark.parametrize("code,setup,make", ENTRY_REFUSALS)
def test_a_refused_session_refuses_the_whole_chunk(client, operator_headers, code, setup, make):
    good_id, good_family = served_session()
    session_id, family_id = served_session(**setup)
    chunk = bundle([entry(good_id), make(session_id)], [good_family, family_id])
    dry = post(client, operator_headers, chunk, dry_run=True)
    assert dry.status_code == 200, dry.text
    assert outcome(dry) == ({"new": 1, "unchanged": 0, "conflict": 0, "refused": 1}, [("new", None), ("refused", code)])
    refused = post(client, operator_headers, chunk)
    assert refused.status_code == 409, refused.text
    assert refused.json()["sessions"][1] == {
        "session_id": chunk["sessions"][1]["session_id"],
        "outcome": "refused",
        "code": code,
    }
    assert len(runs(good_id)) == 1 and len(runs(session_id)) == 1


def three_dimensions(session_id):
    return entry(session_id, dimension_order=ORDER[:3], dimensions={name: dimension() for name in ORDER[:3]})


# L760: a three-dimension entry refuses with main's code, before the entry hash and session checks.
@pytest.mark.parametrize(
    "setup,make,allowed",
    [
        ({}, lambda sid: {**three_dimensions(sid), "entry_sha256": "0" * 64}, True),
        ({}, lambda sid: three_dimensions(uuid4()), True),
        ({"preview": True}, three_dimensions, True),
        ({}, three_dimensions, False),
        ({"unit": frozen_unit(steps_unit.LABEL)}, three_dimensions, True),
        ({"task": 2}, three_dimensions, True),
    ],
    ids=["entry-sha256", "unknown-session", "preview", "family", "other-unit", "task"],
)
def test_a_three_dimension_entry_refuses_as_on_main(client, operator_headers, setup, make, allowed):
    session_id, family_id = served_session(**setup)
    _, other_family = served_session()
    chunk = bundle([make(session_id)], [family_id if allowed else other_family])
    response = post(client, operator_headers, chunk, dry_run=True)
    assert response.status_code == 200, response.text
    assert outcome(response)[1] == [("refused", "steps_record_dimensions_invalid")]


def test_a_session_on_the_recovery_day_unit_imports(client, operator_headers):
    session_id, family_id = served_session(unit=steps_unit.with_sha(recovery_day_unit("recovery_day_v1")))
    response = post(client, operator_headers, bundle([entry(session_id)], [family_id]))
    assert response.status_code == 200, response.text
    assert outcome(response)[1] == [("new", None)]


def test_a_family_outside_family_ids_is_refused(client, operator_headers):
    session_id, _ = served_session()
    _, other_family = served_session()
    response = post(client, operator_headers, bundle([entry(session_id)], [other_family]), dry_run=True)
    assert outcome(response)[1] == [("refused", "score_version_family_not_allowed")]


def test_a_session_of_another_tenant_is_not_found(client, operator_headers):
    other = ensure_session(uuid4(), tenant_id="tenant_b", status="scored")
    response = post(client, operator_headers, bundle([entry(other)], ["family"]), dry_run=True)
    assert outcome(response)[1] == [("refused", "score_version_session_not_found")]


def _pins(**changes):
    return lambda chunk: {**chunk, "pins": {**chunk["pins"], **changes}}


BUNDLE_REFUSALS = [
    ("score_version_format_unknown", lambda chunk: {**chunk, "format": "aiw-score-versions/2"}),
    ("score_version_label_unknown", lambda chunk: {**chunk, "version_label": "draft_12"}),
    # L536: "draft_13" names the lab rubric revision; the version label is recovery_day_v1.
    ("score_version_label_unknown", lambda chunk: {**chunk, "version_label": "draft_13"}),
    ("score_version_source_unknown", lambda chunk: {**chunk, "source": "live"}),
    ("score_version_rubric_pin_mismatch", _pins(rubric_sha256="0" * 64)),
    ("score_version_prompt_pin_mismatch", _pins(prompt_sha256="0" * 64)),
    ("score_version_levels_table_pin_mismatch", _pins(levels_table_sha256="0" * 64)),
    ("score_version_binding_pin_mismatch", _pins(binding_sha256="0" * 64)),
    ("score_version_tier_source_pin_mismatch", _pins(tier_source_sha256="0" * 64)),
    ("score_version_facts_pin_mismatch", _pins(facts_sha256="0" * 64)),
    (
        "score_version_session_id_invalid",
        lambda chunk: {
            **chunk,
            "sessions": [{**chunk["sessions"][0], "session_id": chunk["sessions"][0]["session_id"].upper()}],
        },
    ),
    (
        "score_version_session_id_invalid",
        lambda chunk: {**chunk, "sessions": [{**chunk["sessions"][0], "session_id": 7}]},
    ),
    ("score_version_session_duplicate", lambda chunk: {**chunk, "sessions": chunk["sessions"] * 2}),
]


@pytest.mark.parametrize("code,change", BUNDLE_REFUSALS)
def test_a_bundle_level_failure_is_a_422_code(client, operator_headers, code, change):
    session_id, family_id = served_session()
    for dry_run in (True, False):
        response = post(client, operator_headers, change(bundle([entry(session_id)], [family_id])), dry_run=dry_run)
        assert response.status_code == 422, response.text
        assert response.json()["error_code"] == code
    assert len(runs(session_id)) == 1


def test_body_size_utf8_dry_run_flag_auth_and_organization(client, operator_headers):
    path = f"/v1/operator/organizations/{TENANT}/score-versions/import?dry_run=true"
    headers = {**operator_headers, "Content-Type": "application/json"}
    large = client.post(path, content=b" " * (2 * 1024 * 1024 + 1), headers=headers)
    assert (large.status_code, large.json()["error_code"]) == (413, "bundle_too_large")
    latin = client.post(path, content=b'{"format": "\xff"}', headers=headers)
    assert (latin.status_code, latin.json()["error_code"]) == (422, "bundle_not_utf8")
    session_id, family_id = served_session()
    chunk = bundle([entry(session_id)], [family_id])
    missing_flag = client.post(
        f"/v1/operator/organizations/{TENANT}/score-versions/import", json=chunk, headers=operator_headers
    )
    assert missing_flag.status_code == 422, missing_flag.text
    assert post(client, {}, chunk).status_code == 401
    assert post(client, operator_headers, chunk, tenant="no-such-org").status_code == 404
    assert len(runs(session_id)) == 1


def version_row(session_id):
    with SessionLocal() as db:
        return db.scalars(
            select(ScoreResultModel).where(
                ScoreResultModel.session_id == session_id, ScoreResultModel.scoring_protocol == "steps_v1"
            )
        ).one()


def test_an_imported_row_passes_the_export_score_check(client, operator_headers):
    session_id, family_id = served_session()
    levels = {name: dimension(level=level) for name, level in LEVELS.items()}
    assert (
        post(client, operator_headers, bundle([entry(session_id, dimensions=levels)], [family_id])).status_code == 200
    )

    exported = _score_record(version_row(session_id))

    assert exported["dimension_scores"] == {
        name: {"display_whole_number_out_of_5": level, "raw_0_1": level / 5} for name, level in LEVELS.items()
    }
    # The mean level is 3.5: the export rounds it half up to 4.
    assert exported["overall_score"] == {"display_whole_number_out_of_5": 4, "raw_0_1": 0.7}


def test_a_steps_record_reads_back_unchanged_without_raw_content_retention(client, operator_headers):
    session_id, family_id = served_session()
    with SessionLocal() as db:
        session = db.get(SessionModel, session_id)
        session.policy = {**session.policy, "raw_content_opt_in": False}
        session.raw_content_purged_at = datetime.now(timezone.utc)
        db.commit()
    chunk = bundle([entry(session_id)], [family_id])
    assert post(client, operator_headers, chunk).status_code == 200
    body = {key: value for key, value in chunk["sessions"][0].items() if key not in ("session_id", "task")}
    body["dimensions"] = {
        name: {**value, "cannot_assess": [{"item": "des_2", "reason": "absent_record"}]}
        for name, value in body["dimensions"].items()
    }
    expected = StepsSessionRecord.model_validate(
        {**body, "version_label": "recovery_day_v1", "pins": chunk["pins"], "lab_run_id": "lab-run-1"}
    ).model_dump(mode="json")

    row = version_row(session_id)
    read = scoring_repository.get_score_for_run(UUID(session_id), row.score_run_id)

    assert row.session_record == expected
    assert read.session_record.model_dump(mode="json") == expected
