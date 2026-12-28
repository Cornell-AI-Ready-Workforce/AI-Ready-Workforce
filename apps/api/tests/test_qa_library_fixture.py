import json
from unittest.mock import Mock

import httpx
import pytest

from scripts import qa_library_fixture as module


def _mock_api(monkeypatch, *, status_code=201):
    requests = []

    def handler(request):
        requests.append(request)
        if status_code == 201:
            return httpx.Response(201, json={"access_token": "operator-token"})
        return httpx.Response(status_code, json={"detail": "Not Found"})

    original_client = httpx.Client
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original_client(**kwargs, transport=transport))
    return requests


@pytest.fixture
def qa_operator_env(monkeypatch):
    monkeypatch.delenv("AIW_API_BASE_URL", raising=False)
    monkeypatch.setenv("AIW_PLATFORM_OPERATOR_EMAILS", '["ops-qa@cornell.edu"]')
    monkeypatch.setenv("AIW_PLATFORM_OPERATOR_PASSWORD", "local-ops-qa-password")


def test_fixture_imports_three_named_registered_scenarios_once(client, operator_headers):
    from test_authored_manifest_generation import _TestPipelineClient

    operator = _TestPipelineClient(client, operator_headers)
    first = module.seed_library(operator, folder=module.DEFAULT_FOLDER, count=3)
    assert [(item["name"], item["slug"], item["status"]) for item in first["scenarios"]] == [
        ("E2E library fixture A", "generator-smoke", "published"),
        ("E2E library fixture B", "e2e-library-fixture-b", "published"),
        ("E2E library fixture C", "e2e-library-fixture-c", "published"),
    ]
    again = module.seed_library(operator, folder=module.DEFAULT_FOLDER, count=3)
    assert [item["scenario_id"] for item in again["scenarios"]] == [item["scenario_id"] for item in first["scenarios"]]
    listed = client.get("/v1/operator/scenarios", headers=operator_headers).json()["items"]
    assert sorted((item["name"], item["registered"], item["availability"]) for item in listed) == [
        (f"E2E library fixture {letter}", True, "all") for letter in "ABC"]


def test_fixture_signs_in_as_the_operator_then_seeds(monkeypatch, qa_operator_env, capsys):
    requests = _mock_api(monkeypatch)
    seeded = Mock(return_value={"scenarios": []})
    monkeypatch.setattr(module, "seed_library", seeded)

    assert module.main([]) == 0

    assert [(str(request.url), json.loads(request.content)) for request in requests] == [
        ("http://127.0.0.1:8881/v1/auth/operator-token",
         {"email": "ops-qa@cornell.edu", "password": "local-ops-qa-password"}),
    ]
    [client] = seeded.call_args.args
    assert seeded.call_args.kwargs == {"folder": module.DEFAULT_FOLDER, "count": 3}
    assert (client.base_url, client.headers) == ("http://127.0.0.1:8881", {"Authorization": "Bearer operator-token"})
    assert json.loads(capsys.readouterr().out) == {"scenarios": []}


@pytest.mark.parametrize(("status_code", "message"), [(404, "operator sign-in is disabled"),
                                                      (401, "HTTP 401")])
def test_fixture_stops_when_operator_sign_in_fails(monkeypatch, qa_operator_env, capsys, status_code, message):
    _mock_api(monkeypatch, status_code=status_code)
    seeded = Mock()
    monkeypatch.setattr(module, "seed_library", seeded)

    assert module.main([]) == 1

    seeded.assert_not_called()
    assert message in capsys.readouterr().err


def test_fixture_requires_operator_password_before_any_request(monkeypatch, qa_operator_env, capsys):
    monkeypatch.delenv("AIW_PLATFORM_OPERATOR_PASSWORD")
    requests = _mock_api(monkeypatch)

    assert module.main([]) == 1

    assert requests == []
    assert "AIW_PLATFORM_OPERATOR_PASSWORD" in capsys.readouterr().err


@pytest.mark.parametrize("version", [{"production": True}, {}])
def test_standalone_fixture_refuses_unverified_api_before_library_writes(monkeypatch, capsys, version):
    operator = Mock()
    operator.get.return_value = version
    operator.post.side_effect = AssertionError("unexpected library write")
    monkeypatch.setattr(module, "operator_client", Mock(return_value=operator))
    assert module.main(["--base-url", "https://api.example.test"]) == 1
    assert "non-production" in capsys.readouterr().err
    assert operator.get.call_args.args == ("/v1/meta/version",)
