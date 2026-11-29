from __future__ import annotations

import time
from uuid import UUID

import requests


def download_research_export(export_url: str, *, kind: str, headers: dict[str, str]) -> requests.Response:
    try:
        accepted = requests.post(f"{export_url}/{kind}", headers=headers, timeout=60)
        accepted.raise_for_status()
        if accepted.status_code != 202:
            raise RuntimeError("research_export_submission_invalid")
        job_id = UUID(accepted.json()["job_id"])
        job_url = f"{export_url}/jobs/{job_id}"
        for _ in range(300):
            response = requests.get(job_url, headers=headers, timeout=60)
            response.raise_for_status()
            job = response.json()
            status = job["status"]
            if status == "completed":
                archive = requests.get(f"{job_url}/download", headers=headers, timeout=60)
                archive.raise_for_status()
                return archive
            if status == "failed_permanent":
                raise RuntimeError(f"research_export_job_failed:{job['error_code']}")
            if status not in {"pending", "running", "retrying"}:
                raise RuntimeError("research_export_status_invalid")
            time.sleep(2)
    except requests.RequestException as exc:
        status_code = exc.response.status_code if exc.response is not None else "unavailable"
        raise RuntimeError(f"research_export_http_error:{status_code}") from None
    raise RuntimeError("research_export_job_not_completed")
