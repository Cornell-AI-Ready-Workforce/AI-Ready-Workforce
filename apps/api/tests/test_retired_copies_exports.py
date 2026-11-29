"""L539: stored copies of a retired score in candidate-data.zip and research export archives built before the roll.

The zip nulls the score content of a retired-protocol fairness run, evidence packet, session digest, memory entry
and memory chunk and sets score_status; a chunk whose entry is not exported and the employer and interpretation views
of a session without a served score count as retired (fail closed). It leaves out the export objects whose bundle.json names a retired score
and lists them in the manifest. A steps_v1 copy stays unchanged. The derived research export nulls the
employer_analysis and interpretations payloads of a session without a served steps_v1 score. A research export job
result without schema_version names an archive built before the roll; its download answers 410. Synthetic data only.
"""

import json
from uuid import UUID, uuid4

from helpers import create_frozen_session, create_two_attempt_candidate_workspace_family, persist_scored_result, steps_score
from research_export_helpers import export_job, research_export_storage as research_export_storage
from retired_rows import LEGACY, RETIRED, label, store_retired_score
from test_operator_research_exports import _create_run, _tenant_headers
from test_retired_copies_reads import SUMMARY, TRIGGERS, _digest, _fairness_run, _packet
from test_retired_job_result import _scored
from test_ws19_research_exports import _archive, _jsonl

from sqlalchemy import select, update

from app.db.session import SessionLocal
from app.models.entities import EmployerSessionViewModel, InterpretationViewModel, ScoreRunModel
from app.models.jobs import JobRunModel
from app.models.memory import ContextInjectionTraceModel, MemoryChunkModel
from app.schemas.memory import SessionMemoryDigest
from app.services import platform_operator_exports
from app.services.jobs import process_jobs_once
from app.services.memory import memory_projection_service
from app.services.research_exports import RESEARCH_EXPORT_SCHEMA_VERSION

CODE = "scoring_protocol_retired"
PROTOCOLS = (*RETIRED, "steps_v1")


VIEWS = {"employer_analysis": {"overall_score": 0.8}, "interpretations": {"summary": "Scored 4 out of 5."}}


def _rows(files, table, key="id"):
    return {row[key]: row for row in map(json.loads, files[f"tables/{table}.jsonl"].splitlines())}


def _add_views(db, session_id):
    db.add(EmployerSessionViewModel(session_id=session_id, tenant_id="tenant_a", payload=VIEWS["employer_analysis"],
                                    projection_version="1"))
    db.add(InterpretationViewModel(view_id=str(uuid4()), session_id=session_id, tenant_id="tenant_a",
                                   payload=VIEWS["interpretations"]))


def test_candidate_data_export_cuts_retired_copies(client):
    copies = {}
    for protocol in PROTOCOLS:
        session_id = _scored(protocol)[0]
        score = {"overall_score": 0.6} | ({} if protocol is None else {"scoring_protocol": protocol})
        copies[protocol] = (session_id, _fairness_run([session_id], target=session_id), _packet(session_id, score),
                            _digest(session_id))

    files = platform_operator_exports.read_tenant_candidate_data("tenant_a")

    runs, packets = _rows(files, "fairness_smoke_runs"), _rows(files, "evidence_packets", "packet_id")
    digests, entries = _rows(files, "session_memory_digests", "session_id"), _rows(files, "memory_entries")
    chunks = list(_rows(files, "memory_chunks").values())
    for protocol, (session_id, run_id, packet_id, entry_ids) in copies.items():
        retired = protocol != "steps_v1"
        status = CODE if retired else None
        assert (runs[run_id]["summary"] is None, runs[run_id]["score_status"]) == (retired, status)
        assert runs[run_id]["evidence_refs"]["analyzed_session_ids"] == [session_id]
        assert (packets[packet_id]["packet"] is None, packets[packet_id]["score_status"]) == (retired, status)
        assert packets[packet_id]["continuity_ids"]["session_id"] == session_id
        digest = digests[session_id]
        assert (digest["facts_json"], digest["score_status"]) == ((None, CODE) if retired else (TRIGGERS, None))
        assert (digest["summary_text"] is None, digest["risk_signals"] is None) == (retired, retired)
        for entry_id in entry_ids:
            assert (entries[entry_id]["text_content"] is None, entries[entry_id]["metadata_json"] is None,
                    entries[entry_id]["score_status"]) == (retired, retired, status)
            entry_chunks = [chunk for chunk in chunks if chunk["memory_entry_id"] == entry_id]
            assert entry_chunks and all(
                (chunk["text_content"] is None, chunk["embedding"] is None, chunk["score_status"]) == (retired, retired, status)
                for chunk in entry_chunks)
    assert runs[copies["steps_v1"][1]]["summary"] == SUMMARY
    assert "score_status" in json.loads(files["manifest.json"])["tables"]["memory_chunks"]["columns"]


def test_candidate_data_export_nulls_the_views_of_a_session_without_a_score(client):
    sessions = {"unscored": str(create_frozen_session(status="submitted").id), "steps_v1": _scored("steps_v1")[0]}
    with SessionLocal.begin() as db:
        for session_id in sessions.values():
            _add_views(db, session_id)

    files = platform_operator_exports.read_tenant_candidate_data("tenant_a")

    for table, payload in zip(("employer_session_views", "interpretation_views"), VIEWS.values()):
        rows = _rows(files, table, "session_id")
        assert (rows[sessions["unscored"]]["payload"], rows[sessions["unscored"]]["score_status"]) == (None, CODE)
        assert (rows[sessions["steps_v1"]]["payload"], rows[sessions["steps_v1"]]["score_status"]) == (payload, None)


def test_a_traced_chunk_whose_entry_is_not_exported_counts_as_retired(client):
    """A context trace exports the chunk it names; the chunk's entry, a digest of another session, stays out."""
    digest = SessionMemoryDigest(session_id=str(uuid4()), tenant_id="tenant_a", facts_json=TRIGGERS,
                                 summary_text="Score trigger codes: verified_ai_use.")
    entry_id = str(memory_projection_service.project_session_digest(digest).id)
    with SessionLocal.begin() as db:
        chunk_ids = list(db.scalars(select(MemoryChunkModel.id).where(MemoryChunkModel.memory_entry_id == entry_id)))
        db.add(ContextInjectionTraceModel(
            id=str(uuid4()), session_id=str(create_frozen_session().id), tenant_id="tenant_a", agent_type="assistant",
            actor_role="candidate", mode="assessment", context_keys=[], precedence_order=[], chunk_ids=chunk_ids))

    files = platform_operator_exports.read_tenant_candidate_data("tenant_a")

    chunks = _rows(files, "memory_chunks")
    assert chunk_ids and entry_id not in _rows(files, "memory_entries")
    assert [(chunks[chunk_id]["text_content"], chunks[chunk_id]["embedding"], chunks[chunk_id]["score_status"])
            for chunk_id in chunk_ids] == [(None, None, CODE)] * len(chunk_ids)


def test_candidate_data_export_leaves_out_the_export_objects_of_a_retired_score(client, monkeypatch):
    bundles = {protocol: json.dumps({"json": {"score_result": {"id": _scored(protocol)[2], "overall_score": 0.6}}})
               for protocol in PROTOCOLS}
    objects = {f"object_storage/exports/{name}/{file}": body.encode()
               for name, body in [*bundles.items(), ("unknown", '{"json": {"score_result": {"id": "missing"}}}')]
               for file in ("bundle.json", "scores.csv")}
    objects["object_storage/exports/no-bundle/scores.csv"] = b"session_id,needs_human_review"
    monkeypatch.setattr(platform_operator_exports, "candidate_object_storage_files", lambda _tenant, _runs: objects)

    files = platform_operator_exports.read_tenant_candidate_data("tenant_a")

    kept = sorted(path for path in files if path.startswith("object_storage/"))
    manifest = json.loads(files["manifest.json"])
    assert kept == ["object_storage/exports/steps_v1/bundle.json", "object_storage/exports/steps_v1/scores.csv"]
    assert manifest["candidate_export_object_count"] == 2
    assert manifest["retired_export_objects"] == sorted(set(objects) - set(kept))
    assert files["object_storage/exports/steps_v1/bundle.json"] == bundles["steps_v1"].encode()


def test_a_research_export_built_before_the_roll_answers_410(client, research_export_storage):
    run = _create_run(client, tenant_id="tenant_a", title="Pre-roll export")
    headers = _tenant_headers("tenant_a")
    base = f"/v1/assessment-runs/{run['id']}/research-export"
    accepted = client.post(f"{base}/derived", headers=headers).json()
    assert process_jobs_once(worker_id="research-export-marker")
    url = f"{base}/jobs/{accepted['job_id']}/download"
    with SessionLocal() as db:
        result = db.get(JobRunModel, accepted["job_id"]).result_payload
    assert result["schema_version"] == RESEARCH_EXPORT_SCHEMA_VERSION
    assert client.get(url, headers=headers).status_code == 200

    with SessionLocal.begin() as db:
        db.get(JobRunModel, accepted["job_id"]).result_payload = {
            key: value for key, value in result.items() if key != "schema_version"}
    response = client.get(url, headers=headers)

    assert response.status_code == 410, response.text
    assert response.json()["error_code"] == "research_export_expired"
    assert len(research_export_storage.reads) == 1



def test_derived_research_export_nulls_the_views_of_a_session_without_a_served_steps_score(
        client, admin_headers, research_export_storage):
    family = create_two_attempt_candidate_workspace_family()
    run = client.post("/v1/assessment-runs", headers=admin_headers, json={
        "title": "View run", "task_family_id": str(family.id),
        "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback", "improvement_bonus": True},
    }).json()
    sessions = {}
    cases = ("missing", *map(label, RETIRED), "served_retired", "steps_v1")
    for case in cases:
        participant = client.post(f"/v1/assessment-runs/{run['id']}/participants", headers=admin_headers, json={
            "participant_label": case, "participant_email": f"{case}@example.test"}).json()
        token = participant["start_url"].split("token=", 1)[1]
        sessions[case] = client.post("/v1/assessment-launch", json={"token": token}).json()["session_id"]
    for case, protocol in (*zip(map(label, RETIRED), RETIRED), ("served_retired", LEGACY)):
        store_retired_score(sessions[case], protocol=protocol)
    persist_scored_result(UUID(sessions["steps_v1"]), steps_score(UUID(sessions["steps_v1"])))
    with SessionLocal.begin() as db:
        db.execute(update(ScoreRunModel).where(ScoreRunModel.session_id.in_([sessions[label(name)] for name in RETIRED]))
                   .values(is_current=False))
        for session_id in sessions.values():
            _add_views(db, session_id)

    url = f"/v1/assessment-runs/{run['id']}/research-export/derived"
    with _archive(export_job(client, url, headers=admin_headers)) as archive:
        served = {row["session_id"]: row["served"] for row in _jsonl(archive, "records/scores.jsonl")}
        views = {name: {row["session_id"]: row for row in _jsonl(archive, f"records/{name}.jsonl")} for name in VIEWS}

    assert served == {**{sessions[label(name)]: False for name in RETIRED}, sessions["served_retired"]: True,
                      sessions["steps_v1"]: True}
    for name, payload in VIEWS.items():
        rows = {case: (views[name][session_id]["payload"], views[name][session_id]["score_status"])
                for case, session_id in sessions.items()}
        assert rows == {**dict.fromkeys(cases[:-1], (None, CODE)), "steps_v1": (payload, None)}
