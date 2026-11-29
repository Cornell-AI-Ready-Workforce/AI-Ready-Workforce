from __future__ import annotations

import importlib.util
from pathlib import Path
import re

import pytest
import yaml

from app.services.jobs import process_jobs_until_empty
from family_unit import attach_unit


ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "apps" / "api" / "scripts"


def _write_deck_material(tmp_path: Path, body: bytes, *, artifact_type: str = 'html') -> Path:
    path = tmp_path / 'attempt_1' / 'workforce.html'
    path.parent.mkdir(parents=True)
    path.write_bytes(body)
    path.with_name(path.name + '.metadata.yaml').write_text(yaml.safe_dump({
        'id': 'workforce_deck', 'path': 'workforce.html', 'artifact_type': artifact_type,
        'content_mode': 'deck_html_v1', 'candidate_visible': True,
        'deliverable': 'workforce_deck', 'deliverable_label': 'Workforce plan', 'ai_draft': True,
    }))
    return path


def test_curation_deck_loader_refuses_invalid_body(tmp_path):
    source = (ROOT / 'apps/api/fixtures/deck_v1/sample.html').read_text()
    _write_deck_material(tmp_path, source.replace('data-id="s2"', 'data-id="s1"').encode('utf-8'))
    with pytest.raises(ValueError, match=r"deck_html_invalid:duplicate_id: attempt_1/workforce.html"):
        _load_script('curation_sync').load_material_groups(tmp_path)


def test_curation_deck_loader_requires_html_artifact_type(tmp_path):
    source = (ROOT / 'apps/api/fixtures/deck_v1/sample.html').read_bytes()
    _write_deck_material(tmp_path, source, artifact_type='document')
    with pytest.raises(ValueError, match='deck_artifact_type'):
        _load_script('curation_sync').load_material_groups(tmp_path)


def test_curation_deck_loader_stamps_stable_ids_and_stores_canonical_html(tmp_path):
    from app.core.deck_html import canonicalize_deck, parse_deck

    source = (ROOT / 'apps/api/fixtures/deck_v1/sample.html').read_text()
    source = re.sub(r' data-id="(?!s1-title")[^"]+"', '', source)
    path = _write_deck_material(tmp_path, source.encode())
    module = _load_script('curation_sync')
    first = module.load_material_groups(tmp_path)['attempt_1'][0]
    second = module.load_material_groups(tmp_path)['attempt_1'][0]
    assert first == second
    root = parse_deck(first['content'])
    ids = [node.get('data-id') for node in root.iter() if node.get('data-id')]
    assert ids[:6] == ['s1', 's1-title', 's1-e2', 's1-e3', 's2', 's2-e1']
    assert [node.get('data-id') for node in root.iter('section')] == [f's{n}' for n in range(1, 7)]
    assert 's3-e6' in ids  # Notes are the sixth text element on slide 3.
    assert len(ids) == len(set(ids))
    assert first['content'].encode() == canonicalize_deck(first['content'])
    assert first['metadata']['content_mode'] == 'deck_html_v1'
    path.write_text(first['content'])
    assert module.load_material_groups(tmp_path)['attempt_1'][0] == first


def test_curation_deck_loader_refuses_collision_with_stamped_id(tmp_path):
    source = (ROOT / 'apps/api/fixtures/deck_v1/sample.html').read_text()
    source = source.replace(' data-id="s1-title"', '').replace('data-id="s1-sub"', 'data-id="s1-e1"')
    _write_deck_material(tmp_path, source.encode())
    with pytest.raises(ValueError, match='duplicate_id'):
        _load_script('curation_sync').load_material_groups(tmp_path)


def _load_script(name: str):
    script_path = SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"ws12_{name}", script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_manifest_material(
    tmp_path: Path,
    *,
    attempt_key: str,
    name: str,
) -> None:
    material_path = tmp_path / "materials" / attempt_key / "inputs" / name
    material_path.parent.mkdir(parents=True, exist_ok=True)
    material_path.write_text(f"Synthetic content for {name}\n", encoding="utf-8")
    material_path.with_name(f"{name}.metadata.yaml").write_text(
        yaml.safe_dump(
            {
                "id": name.replace(".", "_"),
                "path": f"inputs/{name}",
                "candidate_visible": True,
                "artifact_type": name.rsplit(".", 1)[-1],
                "deliverable": None,
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def _write_manifest(tmp_path: Path) -> Path:
    _write_manifest_material(
        tmp_path,
        attempt_key="attempt_1",
        name="queue.csv",
    )
    _write_manifest_material(
        tmp_path,
        attempt_key="attempt_1",
        name="policy.md",
    )
    manifest_path = tmp_path / "manifest.yaml"
    manifest_path.write_text(
        yaml.safe_dump(
            {
                "name": "Synthetic support assessment",
                "role_focus": "support_operations",
                "role_context": {"tools": ["dashboard_workspace", "copilot"]},
                "job_description": "Review a synthetic escalation queue.",
                "core_task_description": "Triage the queue and draft a memo.",
                "materials_hints": [
                    {"name": "queue.csv", "hint": "queue.csv"},
                    {"name": "policy.md", "hint": "policy.md"},
                ],
                "constraints": {
                    "synthetic_only": True,
                    "primary_block_id": "policy_judgment",
                },
                "variant_intent": {
                    "summary": "Create one deterministic smoke variant.",
                    "variant_count": 5,
                },
                "flow_config": {
                    "attempt_mode": "single_attempt",
                    "allow_single_attempt": True,
                    "attempts": [
                        {
                            "key": "attempt_1",
                            "pack_variant": "control",
                            "rubric_behavior": "baseline",
                        }
                    ],
                },
                "materials_dir": "materials",
                "publish_template": "publish.yaml",
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return manifest_path


@pytest.mark.parametrize(
    "suffix",
    ["", "retry\x002"]
)
def test_mint_idempotency_suffix_rejects_unsupported_characters(
    tmp_path: Path,
    suffix: str,
) -> None:
    module = _load_script("mint_variant")
    manifest_path = _write_manifest(tmp_path)

    with pytest.raises(ValueError, match="idempotency suffix"):
        module.manifest_idempotency_key(
            manifest_path,
            idempotency_suffix=suffix,
        )


def test_pipeline_client_polls_to_terminal_within_operator_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_script("generation_tooling")
    args = _load_script("mint_variant")._parser().parse_args(["--manifest", "manifest.yaml"])
    client = module.PipelineClient(
        base_url="http://127.0.0.1:8881",
        token="staff-token",
    )
    attempt_seconds = 2 * 270.0
    queue_seconds = 60.0
    persistence_seconds = 60.0
    # Ordinary job retries wait 2 s, then 4 s.
    first_retry = queue_seconds + attempt_seconds
    second_retry = first_retry + 2.0 + attempt_seconds
    completed_at = second_retry + 4.0 + attempt_seconds + persistence_seconds
    elapsed = 0.0

    def fake_get(path: str, *, step: str) -> dict:
        if path.endswith("/result"):
            assert step == "read result for job job-1"
            return {"status": "completed", "result": {"task_family": {"id": "family-1"}}}
        assert path == "/v1/jobs/job-1"
        assert step == "poll job job-1"
        if elapsed < queue_seconds:
            return {"status": "pending"}
        if first_retry <= elapsed < first_retry + 2.0 or second_retry <= elapsed < second_retry + 4.0:
            return {"status": "retrying"}
        return {"status": "completed" if elapsed >= completed_at else "running"}

    def fake_monotonic() -> float:
        return elapsed

    def fake_sleep(seconds: float) -> None:
        nonlocal elapsed
        elapsed += seconds

    monkeypatch.setattr(client, "get", fake_get)
    monkeypatch.setattr(module.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(module.time, "sleep", fake_sleep)

    result = client.poll_job(
        "job-1",
        deadline_seconds=args.poll_deadline_seconds,
        interval_seconds=args.poll_interval,
    )

    assert args.poll_deadline_seconds == 1800.0
    assert result["result"]["task_family"]["id"] == "family-1"
    assert elapsed == completed_at


def test_pipeline_client_timeout_reports_deadline_and_last_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_script("generation_tooling")
    client = module.PipelineClient(
        base_url="http://127.0.0.1:8881",
        token="staff-token",
    )
    elapsed = 0.0

    def fake_get(path: str, *, step: str) -> dict:
        assert path == "/v1/jobs/job-1"
        assert step == "poll job job-1"
        return {"status": "running"}

    def fake_monotonic() -> float:
        return elapsed

    def fake_sleep(seconds: float) -> None:
        nonlocal elapsed
        elapsed += seconds

    monkeypatch.setattr(client, "get", fake_get)
    monkeypatch.setattr(module.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(module.time, "sleep", fake_sleep)

    with pytest.raises(RuntimeError) as exc_info:
        client.poll_job(
            "job-1",
            deadline_seconds=2.5,
            interval_seconds=1.0,
        )

    assert "after 2.5s" in str(exc_info.value)
    assert "last_status={'status': 'running'}" in str(exc_info.value)
    assert elapsed == 2.5


@pytest.mark.parametrize("family_status", ["approved", "published"])
def test_curation_refuses_to_mutate_approved_or_published_family(
    tmp_path: Path,
    family_status: str,
) -> None:
    module = _load_script("curation_sync")
    material_path = tmp_path / "attempt_1" / "inputs" / "queue.csv"
    material_path.parent.mkdir(parents=True)
    material_path.write_text("priority,status\nhigh,open\n", encoding="utf-8")
    material_path.with_name("queue.csv.metadata.yaml").write_text(
        yaml.safe_dump(
            {
                "id": "queue",
                "path": "inputs/queue.csv",
                "candidate_visible": True,
                "artifact_type": "csv",
                "deliverable": None,
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    class _Client:
        def get(self, path: str, *, step: str):
            assert path == "/v1/task-families/family-1"
            assert step == "read task family"
            return {"id": "family-1", "status": family_status}

        def patch(self, *_args, **_kwargs):
            raise AssertionError("published source pack was mutated")

        def post(self, *_args, **_kwargs):
            raise AssertionError("published source pack was reapproved")

    with pytest.raises(
        RuntimeError,
        match=f"cannot synchronize materials in status {family_status}",
    ):
        module.curate_family(
            family_id="family-1",
            materials_dir=tmp_path,
            client=_Client(),
            review_note="Test review.",
        )


def test_batch_participants_rejects_duplicate_email(tmp_path: Path) -> None:
    module = _load_script("batch_participants")
    csv_path = tmp_path / "participants.csv"
    csv_path.write_text(
        "email,participant_label\nsame@example.test,One\nsame@example.test,Two\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate email"):
        module.load_participants(csv_path)


def test_pipeline_client_surfaces_transport_failure_with_step_and_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_script("generation_tooling")

    def fail_request(*args, **kwargs):
        raise module.requests.ConnectionError("connection refused")

    monkeypatch.setattr(module.requests, "request", fail_request)
    client = module.PipelineClient(
        base_url="http://127.0.0.1:8881",
        token="staff-token",
    )

    with pytest.raises(
        RuntimeError,
        match=(
            "validate assessment run failed: request to "
            "http://127.0.0.1:8881/v1/assessment-runs/run-1 failed: "
            "connection refused"
        ),
    ):
        client.get(
            "/v1/assessment-runs/run-1",
            step="validate assessment run",
        )


def test_bootstrap_auth_surfaces_transport_failure_with_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_script("generation_tooling")

    def fail_post(*args, **kwargs):
        raise module.requests.ConnectionError("connection refused")

    monkeypatch.setattr(module.requests, "post", fail_post)

    with pytest.raises(
        RuntimeError,
        match=(
            "issue admin token failed: request to "
            "http://127.0.0.1:8881/v1/auth/token failed: connection refused"
        ),
    ):
        module.issue_role_token(
            base_url="http://127.0.0.1:8881",
            bootstrap_token="bootstrap-token",
            role="admin",
            user_id="operator",
            tenant_id="org_aiw-demo",
        )


def test_data_pack_validation_endpoint_reports_placeholder_failure(
    client,
    admin_headers,
) -> None:
    intake = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json={
            "name": "Validator endpoint assessment",
            "role_focus": "support_operations",
            "role_context": {"tools": ["dashboard_workspace", "copilot"]},
            "job_description": "Review synthetic support escalations.",
            "core_task_description": "Triage the queue and draft a memo.",
            "materials_hints": [
                {"name": "queue.csv", "hint": "queue.csv"},
                {"name": "policy.md", "hint": "policy.md"},
            ],
            "constraints": {
                "synthetic_only": True,
                "primary_block_id": "policy_judgment",
            },
        },
    )
    assert intake.status_code == 201, intake.text
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "validator-report"},
        json={"variant_count": 5},
    )
    assert accepted.status_code == 202, accepted.text
    process_jobs_until_empty()
    result = client.get(
        f"/v1/jobs/{accepted.json()['job_id']}/result",
        headers=admin_headers,
    )
    family = result.json()["result"]["task_family"]
    family_id = family["id"]
    source_pack_id = family["flow_config"]["attempts"][0]["source_pack_id"]
    source_pack = client.get(
        f"/v1/source-packs/{source_pack_id}",
        headers=admin_headers,
    ).json()
    source_pack["materials"][0]["metadata"]["is_placeholder"] = True
    patched = client.patch(
        f"/v1/source-packs/{source_pack_id}",
        headers=admin_headers,
        json={"materials": source_pack["materials"]},
    )
    assert patched.status_code == 200, patched.text
    attach_unit(family_id)

    report = client.post(
        f"/v1/task-families/{family_id}/data-pack/validate",
        headers=admin_headers,
    )

    assert report.status_code == 200, report.text
    assert report.json()["valid"] is False
    assert report.json()["contract_version"] == "1.0"
    assert report.json()["error"].startswith("source_pack_placeholders_present:")
