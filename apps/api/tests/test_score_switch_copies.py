"""Old stored copies stay retired while new copies can use the serving score."""

from uuid import uuid4

from app.db.session import SessionLocal
from app.models.entities import InterpretationViewModel
from app.repositories.store import store
from app.schemas.contracts import InterpretationRequest, InterpretationView
from app.services.interpretation_views import create_interpretation_view
from app.services.platform_operator_exports import read_tenant_candidate_data
from retired_rows import MOVES, job_payloads, store_job
from test_retired_copies_reads import _digest, _fairness_run
from test_retired_copies_exports import _rows
from test_score_switch import imported_pair, switch
from test_score_version_import import registered_tenant  # noqa: F401


def test_old_session_copies_jobs_and_archive_members_stay_retired(client, operator_headers, admin_headers, monkeypatch):
    first, _, _, chunk = imported_pair(client, operator_headers, monkeypatch)
    sid = str(first.id)
    memory_ids = _digest(first.id)
    fairness_id = _fairness_run([sid], target=sid)
    jobs = [store_job(kind, sid, request=request, result=result) for kind in
            ("interpretation_generate", "session_digest_refresh", "fairness_smoke_run")
            for request, result in [job_payloads(kind, sid, uuid4(), MOVES)]]
    view = InterpretationView(view_id=uuid4(), session_id=first.id, breakdown={"dimension_scores": {"discernment": 0.6}},
        scoring_version_lock={"scorer_version": "1.1.0", "rubric_version": "0.1.0",
                              "task_family_version": "1.0.0", "model_id": "retired-model"})
    with SessionLocal.begin() as db:
        db.add(InterpretationViewModel(view_id=str(view.view_id), session_id=sid, tenant_id="tenant_a",
                                       payload=view.model_dump(mode="json")))
    assert switch(client, operator_headers, chunk).status_code == 200
    paths = [f"/v1/reports/{sid}/interpretations/{view.view_id}", f"/v1/memory/session-digests/{sid}",
             f"/v1/fairness/smoke-runs/{fairness_id}", *[f"/v1/jobs/{job}/result" for job in jobs]]
    for path in paths:
        response = client.get(path, headers=admin_headers)
        assert response.status_code == 409, (path, response.text)
        assert response.json()["error_code"] == "scoring_protocol_retired"
    memory = client.get("/v1/memory/entries", headers=admin_headers).json()["items"]
    assert all(row["text_content"] is None and row["score_status"] == "scoring_protocol_retired"
               for row in memory if row["id"] in memory_ids)
    files = read_tenant_candidate_data("tenant_a")
    for table, key in (("session_memory_digests", "session_id"), ("interpretation_views", "view_id"),
                       ("memory_entries", "id"), ("memory_chunks", "id"), ("fairness_smoke_runs", "id"), ("job_runs", "id")):
        rows = list(_rows(files, table, key).values())
        assert rows and all(row["score_status"] == "scoring_protocol_retired" for row in rows)
    assert _rows(files, "employer_session_views", "session_id")[sid]["payload"]["score"] == 80
    new_view = create_interpretation_view(first.id, InterpretationRequest(), tenant_id="tenant_a")
    response = client.get(f"/v1/reports/{sid}/interpretations/{new_view.view_id}", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.json()["breakdown"]["dimension_scores"]["discernment"] == 0.8
    # Existing content is retained, including its stored bytes; the guard controls reads.
    assert store.interpretation_views[view.view_id]["payload"] == view.model_dump(mode="json")
