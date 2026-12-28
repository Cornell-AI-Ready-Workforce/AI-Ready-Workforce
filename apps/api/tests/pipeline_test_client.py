"""The pipeline client double for script tests: it sends each call through the TestClient and runs queued jobs.

The legacy mint API has no scoring-unit field. Only for those tenant fixtures, insert the unit before
data-pack validation. Bundle import tests use the real operator HTTP path and never need this insertion.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.services.jobs import process_jobs_until_empty
from family_unit import store_missing_unit
from scripts.seed_units import folder_unit

VALIDATE = re.compile(r"/task-families/([^/]+)/data-pack/validate$")


class _TestPipelineClient:
    def __init__(self, client, headers: dict[str, str], *, unit: dict[str, Any] | Path | bool = True) -> None:
        self.client = client
        self.base_url = str(client.base_url)
        self.headers = headers
        self.unit = folder_unit(unit) if isinstance(unit, Path) else unit

    def mint_and_curate(self, manifest: Path) -> dict:
        """Build a tenant draft for tests of non-bundle family endpoints."""
        from scripts.curation_sync import curate_family
        from scripts.mint_variant import load_manifest, mint_variant

        minted = mint_variant(manifest_path=manifest, client=self, poll_deadline_seconds=30, poll_interval=0.01)
        family_id = minted["task_family_id"]
        curated = curate_family(
            family_id=family_id, materials_dir=manifest.parent / load_manifest(manifest)["materials_dir"],
            client=self, review_note="Test curator reviewed the synthetic materials.",
        )
        return {"task_family_id": family_id, "validator_report": curated["validator_report"]}

    def request(
        self,
        method: str,
        path: str,
        *,
        expected_status: int | tuple[int, ...],
        step: str,
        json_payload: dict | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict:
        validated = VALIDATE.search(path) if method == "POST" and self.unit is not False else None
        if validated:
            store_missing_unit(validated.group(1), None if self.unit is True else self.unit)
        response = self.client.request(
            method,
            path,
            headers={**self.headers, **(headers or {})},
            json=json_payload,
        )
        if response.status_code not in (expected_status if isinstance(expected_status, tuple) else (expected_status,)):
            raise RuntimeError(
                f"{step} failed: status={response.status_code} "
                f"expected={expected_status} body={response.text}"
            )
        payload = response.json()
        assert isinstance(payload, dict)
        return payload

    def get(self, path: str, *, step: str) -> dict:
        return self.request(
            "GET",
            path,
            expected_status=200,
            step=step,
        )

    def post(
        self,
        path: str,
        *,
        expected_status: int | tuple[int, ...],
        step: str,
        json_payload: dict | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict:
        return self.request(
            "POST",
            path,
            expected_status=expected_status,
            step=step,
            json_payload=json_payload,
            headers=headers,
        )

    def patch(
        self,
        path: str,
        *,
        step: str,
        json_payload: dict,
    ) -> dict:
        return self.request(
            "PATCH",
            path,
            expected_status=200,
            step=step,
            json_payload=json_payload,
        )

    def poll_job(
        self,
        job_id: str,
        *,
        deadline_seconds: float,
        interval_seconds: float,
    ) -> dict:
        assert deadline_seconds > 0
        assert interval_seconds > 0
        process_jobs_until_empty()
        status = self.get(
            f"/v1/jobs/{job_id}",
            step=f"poll job {job_id}",
        )
        if status["status"] != "completed":
            raise RuntimeError(
                f"job {job_id} failed: code={status.get('error_code')} "
                f"detail={status.get('error_detail')}"
            )
        return self.get(
            f"/v1/jobs/{job_id}/result",
            step=f"read result for job {job_id}",
        )
