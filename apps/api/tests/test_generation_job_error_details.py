"""Generation refusals that keep their code through the durable job sanitizer."""

from dataclasses import replace

import pytest

from app.schemas.source_packs import SourcePackMaterial
from app.services import jobs
from app.services.generate_job_materials import html_material
from test_job_error_details import MARKER, _assert_safe, _job


SOURCE = {"candidate_visible": True, "artifact_type": "md"}


# One case per converter refusal code that html_material can raise; material_conversion_not_applicable cannot
# reach a job, because html_material converts only what converted_mode names.
@pytest.mark.parametrize(("content", "metadata", "code"), [
    ("# Policy\n\nText.\n", {**SOURCE, "content_mode": "summary"}, "material_conversion_summary_access"),
    ("See ![chart](chart.png)", SOURCE, "material_conversion_unsupported"),
    ("{", {"candidate_visible": True, "artifact_type": "document", "content_mode": "document_v1"},
     "material_conversion_invalid"),
])
def test_generation_keeps_each_conversion_refusal_code_through_storage_and_reads(client, admin_headers, monkeypatch,
                                                                                 content, metadata, code):
    job_id = _job("generate")
    material = SourcePackMaterial(id=MARKER, title="policy.md", content=content, metadata=metadata)

    def fail(_job):
        html_material(material)

    monkeypatch.setitem(jobs.JOB_TYPES, "generate", replace(jobs.JOB_TYPES["generate"], run=fail))
    assert jobs.process_jobs_once()
    payload = _assert_safe(client, admin_headers, job_id, "MaterialConversionError")
    assert payload["last_error_detail"] == f"{code}; error_class=MaterialConversionError"
    assert (payload["error_code"], payload["status"]) == ("validation_error", "failed_permanent")
