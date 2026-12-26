"""Run the seed scripts against the in-process API and its test database."""

import requests

from scripts.generation_tooling import PipelineClient


def connect_seed(monkeypatch, module, client, operator_headers):
    def send(method, url, *, timeout, **kwargs):
        return client.request(method, url, **kwargs)

    def operator(base_url):
        token = operator_headers["Authorization"].removeprefix("Bearer ")
        return PipelineClient(base_url=base_url, token=token)

    monkeypatch.setattr(module, "operator_client", operator)
    monkeypatch.setattr(requests, "request", send)
    monkeypatch.setattr(requests, "get", lambda url, **kwargs: send("GET", url, **kwargs))
    monkeypatch.setattr(requests, "post", lambda url, **kwargs: send("POST", url, **kwargs))
    monkeypatch.delenv("AIW_API_TOKEN", raising=False)
    monkeypatch.delenv("AIW_QA_OPERATOR_TOKEN", raising=False)
    monkeypatch.setenv("AIW_BOOTSTRAP_TOKEN", "aiw-bootstrap-dev")
    monkeypatch.setenv("AIW_API_BASE_URL", "http://testserver")
