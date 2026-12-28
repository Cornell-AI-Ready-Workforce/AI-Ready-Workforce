"""AWS calls that hold a worker slot or the worker main loop end soon."""

import pytest

from app.services import job_queue_metrics
from app.services.assessment_invites import InviteDeliveryConfig, _ses_client


@pytest.fixture(autouse=True)
def aws_environment(monkeypatch):
    for name, value in {"AWS_DEFAULT_REGION": "us-west-2", "AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test",
                        "AWS_CONFIG_FILE": "/dev/null", "AWS_SHARED_CREDENTIALS_FILE": "/dev/null"}.items():
        monkeypatch.setenv(name, value)


def test_ses_client_waits_for_acceptance_and_sends_once() -> None:
    client = _ses_client(InviteDeliveryConfig(
        provider="ses", from_email="a@example.test", api_key=None,
        app_base_url="https://example.test", ses_region="us-east-1"))
    config = client.meta.config
    assert (config.connect_timeout, config.read_timeout, config.retries["total_max_attempts"]) == (3, 60, 1)
    assert client.meta.region_name == "us-east-1"


def test_cloudwatch_client_has_short_deadlines_and_one_retry() -> None:
    config = job_queue_metrics._cloudwatch_client().meta.config
    assert (config.connect_timeout, config.read_timeout, config.retries["total_max_attempts"]) == (2, 5, 2)
