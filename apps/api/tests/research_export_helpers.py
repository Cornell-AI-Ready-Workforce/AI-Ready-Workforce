from __future__ import annotations

import io

import boto3
import pytest
from botocore.response import StreamingBody

from app.core.config import get_settings
from app.services.jobs import process_jobs_once


class MemoryS3:
    def __init__(self):
        self.objects = {}
        self.writes = []
        self.reads = []

    def put_object(self, **kwargs):
        self.writes.append(kwargs)
        self.objects[(kwargs["Bucket"], kwargs["Key"])] = kwargs["Body"]
        return {"ETag": '"fixture-etag"'}

    def upload_fileobj(self, body, bucket, key, *, ExtraArgs):
        chunks = []
        while chunk := body.read(64 * 1024):
            chunks.append(chunk)
        self.put_object(Bucket=bucket, Key=key, Body=b"".join(chunks), **ExtraArgs)

    def delete_object(self, *, Bucket, Key):
        self.objects.pop((Bucket, Key), None)

    def get_object(self, *, Bucket, Key):
        body = self.objects[(Bucket, Key)]
        source = io.BytesIO(body)
        stream = StreamingBody(source, len(body))
        self.reads.append(source)
        return {"Body": stream}


@pytest.fixture
def research_export_storage(monkeypatch):
    storage = MemoryS3()
    monkeypatch.setattr(get_settings(), "object_storage_backend", "s3")
    monkeypatch.setattr(boto3, "client", lambda service, **kwargs: storage)
    return storage


def export_job(client, url, *, headers):
    accepted = client.post(url, headers=headers)
    if accepted.status_code != 202:
        return accepted
    job_url = f"{url.rsplit('/', 1)[0]}/jobs/{accepted.json()['job_id']}"
    for _ in range(100):
        response = client.get(job_url, headers=headers)
        if response.json()["status"] == "completed":
            return client.get(f"{job_url}/download", headers=headers)
        if response.json()["status"] in {"retrying", "failed_permanent"}:
            return response
        assert process_jobs_once(worker_id="research-export-test")
    raise AssertionError("research export did not complete")
