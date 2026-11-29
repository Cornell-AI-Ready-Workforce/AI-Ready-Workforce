from app.core import telemetry
from app.services.job_catalog import build_job_catalog


def test_telemetry_job_types_equal_the_job_catalog():
    # app.core may not import app.services (.importlinter), so telemetry keeps its own list.
    assert telemetry._JOB_TYPES == set(build_job_catalog())
