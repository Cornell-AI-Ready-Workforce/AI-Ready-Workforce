"""L539: staff reads of a stored copy of a retired score.

A fairness smoke run, an evidence packet, a session digest and a memory entry keep a copy of a score. A single read
of a copy of a score whose protocol is not steps_v1 answers 409 scoring_protocol_retired; the fairness and memory
entry lists null the score content and set score_status; a steps_v1 copy stays unchanged. Synthetic data only.
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from retired_rows import LEGACY
from retired_rows import detail as retired_detail
from test_retired_job_result import _scored
from tests_tenancy_postgres.staff_identity import provisioned_access_token

from app.repositories.store import store
from app.schemas.contracts import EvidencePacket, EvidencePacketContinuityIds
from app.schemas.fairness import FairnessSmokeRun
from app.schemas.memory import SessionMemoryDigest
from app.services.memory import memory_projection_service
from app.services.org_directory import ensure_organization

# Shared protocol classification is pinned on all values in test_retired_scoring_protocols.
CONSUMER_PROTOCOLS = ("moves_v1", None)

CODE = "scoring_protocol_retired"
PROTOCOLS = (*CONSUMER_PROTOCOLS, "steps_v1")
SUMMARY = {"group_metrics": {"overall": {"sample_size": 1, "mean_score": 0.6}}}
TRIGGERS = {"trigger_codes": ["verified_ai_use"]}


def _refused(response, expected):
    assert response.status_code == 409, response.text
    assert (response.json()["error_code"], response.json()["detail"]) == (CODE, expected)


def _fairness_run(session_ids, target=None):
    run = FairnessSmokeRun(tenant_id="tenant_a", scope="tenant_recent", summary=SUMMARY, target_session_id=target,
                           evidence_refs={"sample_size": len(session_ids), "analyzed_session_ids": session_ids})
    store.fairness_smoke_runs[run.id] = run.model_dump(mode="json")
    return str(run.id)


def _packet(session_id, score):
    ids = EvidencePacketContinuityIds(task_family_id=uuid4(), session_id=session_id, submission_id=session_id,
                                      score_result_id=uuid4(), review_id=uuid4(), calibration_snapshot_id="default",
                                      export_id=uuid4())
    packet = EvidencePacket(packet_id=uuid4(), tenant_id="tenant_a", session_id=session_id, continuity_ids=ids,
                            score=score)
    store.evidence_packets[packet.packet_id] = {
        "packet_id": str(packet.packet_id), "tenant_id": "tenant_a", "session_id": str(session_id),
        "schema_version": packet.schema_version, "continuity_ids": ids.model_dump(mode="json"),
        "packet": packet.model_dump(mode="json", by_alias=True), "created_at": packet.created_at.isoformat()}
    return str(packet.packet_id)


def _digest(session_id, facts=TRIGGERS):
    """Store a digest and project it and an interpretation view of the session into memory entries."""
    digest = SessionMemoryDigest(session_id=session_id, tenant_id="tenant_a", facts_json=facts,
                                 summary_text="Session has 3 scoring evidence events. Score trigger codes: verified_ai_use.",
                                 risk_signals=list(facts.get("trigger_codes", [])))
    store.session_memory_digests[session_id] = digest.model_dump(mode="json")
    view = SimpleNamespace(view_id=uuid4(), session_id=session_id, breakdown={"discernment": 0.6})
    store.interpretation_views[view.view_id] = {"session_id": str(session_id), "tenant_id": "tenant_a",
                                                "payload": {"breakdown": view.breakdown}}
    entries = [memory_projection_service.project_session_digest(digest),
               memory_projection_service.project_interpretation_view(view, tenant_id="tenant_a")]
    return [str(entry.id) for entry in entries]


def _other_tenant():
    ensure_organization("tenant_b")
    token = provisioned_access_token(role="admin", user_id="admin_b", tenant_id="tenant_b").access_token
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("protocol", PROTOCOLS)
def test_fairness_run_over_a_retired_score(client, admin_headers, protocol):
    run_id = _fairness_run([_scored(protocol)[0]])

    detail = client.get(f"/v1/fairness/smoke-runs/{run_id}", headers=admin_headers)
    listed = next(item for item in client.get("/v1/fairness/smoke-runs", headers=admin_headers).json()["items"]
                  if item["id"] == run_id)

    if protocol == "steps_v1":
        assert detail.status_code == 200, detail.text
        assert (detail.json()["summary"], detail.json()["score_status"]) == (SUMMARY, None)
        assert (listed["summary"], listed["score_status"]) == (SUMMARY, None)
    else:
        _refused(detail, retired_detail(protocol))
        assert (listed["summary"], listed["score_status"]) == (None, CODE)
    assert listed["evidence_refs"]["sample_size"] == 1


def test_fairness_run_fails_closed_and_a_run_without_sessions_is_live(client, admin_headers):
    unscored, empty = _fairness_run([str(uuid4())]), _fairness_run([])

    _refused(client.get(f"/v1/fairness/smoke-runs/{unscored}", headers=admin_headers), f"{CODE}:unset")
    assert client.get(f"/v1/fairness/smoke-runs/{empty}", headers=admin_headers).status_code == 200


@pytest.mark.parametrize("protocol", PROTOCOLS)
def test_evidence_packet_over_a_retired_score(client, admin_headers, protocol):
    session_id = _scored(protocol)[0]
    # The None kind is a dump without the scoring_protocol key; the others name theirs.
    score = {"overall_score": 0.6} | ({} if protocol is None else {"scoring_protocol": protocol})

    response = client.get(f"/v1/evidence-packets/{_packet(session_id, score)}", headers=admin_headers)

    if protocol == "steps_v1":
        assert response.status_code == 200, response.text
        assert response.json()["score"] == score
    else:
        _refused(response, retired_detail(protocol, dump=True))


@pytest.mark.parametrize("protocol", PROTOCOLS)
def test_session_digest_and_memory_entries_over_a_retired_score(client, admin_headers, protocol):
    session_id = _scored(protocol)[0]
    entry_ids = _digest(session_id)

    digest = client.get(f"/v1/memory/session-digests/{session_id}", headers=admin_headers)
    entries = {item["id"]: item for item in client.get("/v1/memory/entries", headers=admin_headers).json()["items"]}

    listed = [entries[entry_id] for entry_id in entry_ids]
    if protocol == "steps_v1":
        assert digest.status_code == 200, digest.text
        assert digest.json()["facts_json"] == TRIGGERS
        assert [item["score_status"] for item in listed] == [None, None]
        assert "verified_ai_use" in listed[0]["text_content"] and "0.6" in listed[1]["text_content"]
        assert listed[0]["metadata_json"]["facts_json"] == TRIGGERS
    else:
        _refused(digest, retired_detail(protocol))
        assert [(item["text_content"], item["metadata_json"], item["score_status"]) for item in listed] == [
            (None, None, CODE), (None, None, CODE)]
    assert [item["source_entity_type"] for item in listed] == ["session_digest", "interpretation_view"]


@pytest.mark.parametrize("protocol", CONSUMER_PROTOCOLS)
def test_a_digest_without_trigger_codes_holds_no_score(client, admin_headers, protocol):
    session_id = _scored(protocol)[0]
    entry_id = _digest(session_id, facts={"trigger_codes": []})[0]

    digest = client.get(f"/v1/memory/session-digests/{session_id}", headers=admin_headers)
    entry = next(item for item in client.get("/v1/memory/entries", headers=admin_headers).json()["items"]
                 if item["id"] == entry_id)

    assert digest.status_code == 200, digest.text
    assert entry["score_status"] is None and entry["text_content"]


def test_another_tenant_gets_404_for_retired_copies(client):
    session_id = _scored(LEGACY)[0]
    paths = [f"/v1/fairness/smoke-runs/{_fairness_run([session_id])}",
             f"/v1/evidence-packets/{_packet(session_id, {'overall_score': 0.6})}",
             f"/v1/memory/session-digests/{session_id}"]
    _digest(session_id)
    headers = _other_tenant()

    assert [client.get(path, headers=headers).status_code for path in paths] == [404, 404, 404]
