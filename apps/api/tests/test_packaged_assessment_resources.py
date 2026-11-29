import os
from pathlib import Path
import shutil
import subprocess
import sys


def test_backend_loads_assessment_resources_without_repository_docs(tmp_path):
    backend = tmp_path / "deployment" / "api"
    shutil.copytree(
        Path(__file__).resolve().parents[1] / "app",
        backend / "app",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from app.services.platform_templates import get_assessment_template_detail\n"
            "from app.services.source_packs import _load_calibration_anchors_for_sample\n"
            "detail = get_assessment_template_detail('tpl_data_analyst_midlevel_retention')\n"
            "assert detail.review_form is not None, 'Packaged review form is missing'\n"
            "assert detail.review_form.rubric_dimension_prompts\n"
            "for sample in ('data_analyst_retention', 'evidence_audit'):\n"
            "    anchors = _load_calibration_anchors_for_sample(sample)\n"
            "    assert {anchor['tier'] for anchor in anchors} == {'strong', 'borderline', 'weak'}, sample\n",
        ],
        cwd=backend,
        env={**os.environ, "PYTHONPATH": str(backend)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
