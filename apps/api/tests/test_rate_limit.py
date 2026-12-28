"""Rate-limit stores (audit #9).

Production rate limiting runs on Redis/ElastiCache so the limit is shared
across the API tasks; dev/test fall back to an in-process store so the suite
needs no Redis server. Both implement the same fixed-window contract.
"""

import fakeredis
import pytest
from fastapi import Request

from app.core.config import get_settings
from app.core.rate_limit import (
    AUTH_TOKEN_RATE_LIMIT,
    DEV_PORTAL_RATE_LIMIT,
    EMAIL_SEND_RATE_LIMIT,
    InMemoryRateLimitStore,
    ORG_INVITE_ACCEPT_RATE_LIMIT,
    RedisRateLimitStore,
    SSO_START_RATE_LIMIT,
    assessment_public_rate_limit,
    client_ip,
)


def _request_with_client_and_forwarded_for(
    *,
    direct_client: str,
    forwarded_for: str,
) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/v1/assessment-launch",
            "headers": [
                (b"x-forwarded-for", forwarded_for.encode("ascii")),
            ],
            "client": (direct_client, 443),
        }
    )


def test_client_ip_ignores_spoofed_forwarded_for_with_no_trusted_hops(
    monkeypatch,
):
    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", 0)
    request = _request_with_client_and_forwarded_for(
        direct_client="192.0.2.10",
        forwarded_for="203.0.113.90, 198.51.100.90",
    )

    assert client_ip(request) == "192.0.2.10"


def test_client_ip_uses_only_last_forwarded_entry_with_one_trusted_hop(
    monkeypatch,
):
    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", 1)
    request = _request_with_client_and_forwarded_for(
        direct_client="192.0.2.11",
        forwarded_for="203.0.113.91, 198.51.100.91",
    )

    assert client_ip(request) == "198.51.100.91"


def test_in_memory_store_allows_up_to_limit_then_blocks():
    store = InMemoryRateLimitStore()
    assert store.count("bucket:ip") == 0
    for i in range(5):
        allowed, count = store.hit("bucket:ip", limit=5, window_seconds=60)
        assert allowed is True
        assert count == i + 1
        assert store.count("bucket:ip") == count
    allowed, count = store.hit("bucket:ip", limit=5, window_seconds=60)
    assert allowed is False
    assert count == 6


def test_in_memory_store_isolates_keys():
    store = InMemoryRateLimitStore()
    store.hit("a", limit=1, window_seconds=60)
    blocked, _ = store.hit("a", limit=1, window_seconds=60)
    assert blocked is False
    # A different identity is unaffected.
    allowed, count = store.hit("b", limit=1, window_seconds=60)
    assert allowed is True
    assert count == 1


def test_in_memory_reset_clears_counts():
    store = InMemoryRateLimitStore()
    store.hit("k", limit=1, window_seconds=60)
    assert store.hit("k", limit=1, window_seconds=60)[0] is False
    store.reset()
    allowed, count = store.hit("k", limit=1, window_seconds=60)
    assert allowed is True
    assert count == 1


def test_redis_store_fixed_window_blocks_over_limit():
    store = RedisRateLimitStore(fakeredis.FakeRedis(decode_responses=True))
    assert store.count("bucket:ip") == 0
    for i in range(3):
        allowed, count = store.hit("bucket:ip", limit=3, window_seconds=60)
        assert allowed is True
        assert count == i + 1
        assert store.count("bucket:ip") == count
    allowed, count = store.hit("bucket:ip", limit=3, window_seconds=60)
    assert allowed is False
    assert count == 4


def test_redis_store_sets_a_ttl_that_does_not_extend_each_hit():
    client = fakeredis.FakeRedis(decode_responses=True)
    store = RedisRateLimitStore(client)
    store.hit("k", limit=10, window_seconds=100)
    ttl_after_first = client.ttl("k")
    assert ttl_after_first > 0
    store.hit("k", limit=10, window_seconds=100)
    # Fixed window: the TTL is anchored at the first hit (EXPIRE NX), so it
    # never grows as the attacker keeps hitting.
    assert client.ttl("k") <= ttl_after_first


# --- Route wiring (audit #9): the abuse-prone routes throttle per client IP. ---


def test_sso_start_route_throttles_per_ip(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "sso_enabled", True)
    headers = {"X-Forwarded-For": "203.0.113.10"}
    responses = [
        client.get("/v1/auth/sso/tenant_a/start", headers=headers)
        for _ in range(SSO_START_RATE_LIMIT + 1)
    ]
    assert all(r.status_code != 429 for r in responses[:SSO_START_RATE_LIMIT])
    blocked = responses[-1]
    assert blocked.status_code == 429
    assert blocked.headers.get("Retry-After")


def test_auth_token_route_throttles_per_ip(client):
    headers = {"X-Forwarded-For": "203.0.113.11", "X-Bootstrap-Token": "wrong"}
    body = {"role": "admin", "user_id": "u1", "tenant_id": "tenant_a"}
    responses = [
        client.post("/v1/auth/token", headers=headers, json=body)
        for _ in range(AUTH_TOKEN_RATE_LIMIT + 1)
    ]
    assert all(r.status_code != 429 for r in responses[:AUTH_TOKEN_RATE_LIMIT])
    assert responses[-1].status_code == 429
    assert responses[-1].headers.get("Retry-After")


def test_launch_and_candidate_token_exchange_have_matching_rate_limits(client):
    limit = assessment_public_rate_limit()
    routes = (
        ("/v1/assessment-launch", "203.0.113.31"),
        ("/v1/auth/candidate-session-token", "203.0.113.32"),
    )

    for route, ip_address in routes:
        responses = [
            client.post(
                route,
                headers={"X-Forwarded-For": ip_address},
                json={"token": "not-a-valid-launch-token"},
            )
            for _ in range(limit + 1)
        ]
        assert all(
            response.status_code != 429
            for response in responses[:limit]
        )
        assert responses[-1].status_code == 429
        assert responses[-1].headers.get("Retry-After")


def test_assessment_launch_rate_limit_resolves_config_per_request(
    client,
    monkeypatch,
):
    monkeypatch.setattr(get_settings(), "assessment_public_rate_limit", 2)

    responses = [
        client.post(
            "/v1/assessment-launch",
            json={"token": "not-a-valid-launch-token"},
        )
        for _ in range(3)
    ]

    assert all(response.status_code != 429 for response in responses[:2])
    assert responses[-1].status_code == 429


def test_assessment_launch_rate_limit_uses_last_forwarded_for_entry(client):
    limit = assessment_public_rate_limit()
    responses = [
        client.post(
            "/v1/assessment-launch",
            headers={
                "X-Forwarded-For": (
                    f"203.0.113.{request_number}, 198.51.100.41"
                )
            },
            json={"token": "not-a-valid-launch-token"},
        )
        for request_number in range(
            1,
            limit + 2,
        )
    ]

    assert all(
        response.status_code != 429
        for response in responses[:limit]
    )
    assert responses[-1].status_code == 429


def test_assessment_launch_rate_limit_isolates_distinct_trusted_forwarded_ips(
    client,
    monkeypatch,
):
    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", 1)
    limit = assessment_public_rate_limit()
    first_ip_responses = [
        client.post(
            "/v1/assessment-launch",
            headers={"X-Forwarded-For": "203.0.113.61"},
            json={"token": "not-a-valid-launch-token"},
        )
        for _ in range(limit + 1)
    ]

    assert first_ip_responses[-1].status_code == 429
    distinct_ip_response = client.post(
        "/v1/assessment-launch",
        headers={"X-Forwarded-For": "203.0.113.62"},
        json={"token": "not-a-valid-launch-token"},
    )
    assert distinct_ip_response.status_code != 429


def test_dev_login_route_throttles_per_ip(client):
    headers = {"X-Forwarded-For": "203.0.113.12", "X-Bootstrap-Token": "wrong"}
    body = {"org_slug": "acme", "user_id": "u1"}
    responses = [
        client.post("/v1/dev/login-as", headers=headers, json=body)
        for _ in range(DEV_PORTAL_RATE_LIMIT + 1)
    ]
    assert all(r.status_code != 429 for r in responses[:DEV_PORTAL_RATE_LIMIT])
    assert responses[-1].status_code == 429
    assert responses[-1].headers.get("Retry-After")


def test_email_send_route_throttles_per_ip(client, admin_headers):
    headers = {
        **admin_headers,
        "X-Forwarded-For": "203.0.113.41",
    }
    responses = [
        client.post(
            "/v1/assessment-participants/"
            "00000000-0000-0000-0000-000000000000/send-invite",
            headers=headers,
        )
        for _ in range(EMAIL_SEND_RATE_LIMIT + 1)
    ]
    assert all(
        response.status_code == 404
        for response in responses[:EMAIL_SEND_RATE_LIMIT]
    )
    assert responses[-1].status_code == 429
    assert responses[-1].headers.get("Retry-After")


def test_org_invite_send_route_uses_email_send_throttle(
    client,
    admin_headers,
):
    headers = {
        **admin_headers,
        "X-Forwarded-For": "203.0.113.42",
    }
    responses = [
        client.post(
            "/v1/team/invites/"
            "00000000-0000-0000-0000-000000000000/send",
            headers=headers,
        )
        for _ in range(EMAIL_SEND_RATE_LIMIT + 1)
    ]
    assert all(
        response.status_code == 404
        for response in responses[:EMAIL_SEND_RATE_LIMIT]
    )
    assert responses[-1].status_code == 429
    assert responses[-1].headers.get("Retry-After")


def test_assessment_run_batch_send_route_uses_email_send_throttle(
    client,
    admin_headers,
):
    headers = {
        **admin_headers,
        "X-Forwarded-For": "203.0.113.44",
    }
    responses = [
        client.post(
            "/v1/assessment-runs/"
            "00000000-0000-0000-0000-000000000000/send-invites",
            headers=headers,
        )
        for _ in range(EMAIL_SEND_RATE_LIMIT + 1)
    ]
    assert all(
        response.status_code == 404
        for response in responses[:EMAIL_SEND_RATE_LIMIT]
    )
    assert responses[-1].status_code == 429
    assert responses[-1].headers.get("Retry-After")


def test_org_invite_accept_route_throttles_per_ip(client):
    headers = {"X-Forwarded-For": "203.0.113.43"}
    responses = [
        client.post(
            "/v1/team/invites/accept",
            headers=headers,
            json={
                "invite_token": "not-a-valid-token",
                "display_name": "Invited Staff",
            },
        )
        for _ in range(ORG_INVITE_ACCEPT_RATE_LIMIT + 1)
    ]
    assert all(
        response.status_code == 404
        for response in responses[:ORG_INVITE_ACCEPT_RATE_LIMIT]
    )
    assert responses[-1].status_code == 429
    assert responses[-1].headers.get("Retry-After")


def test_rate_limit_isolates_distinct_ips(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", 1)
    monkeypatch.setattr(get_settings(), "sso_enabled", True)
    for _ in range(SSO_START_RATE_LIMIT + 1):
        flooded = client.get(
            "/v1/auth/sso/tenant_a/start",
            headers={"X-Forwarded-For": "203.0.113.20"},
        )
    assert flooded.status_code == 429
    # A flood from one IP must not throttle a different caller.
    resp = client.get(
        "/v1/auth/sso/tenant_a/start",
        headers={"X-Forwarded-For": "203.0.113.21"},
    )
    assert resp.status_code != 429


def test_staff_sign_in_ip_limit_applies_across_distinct_emails(client, operator_headers):
    from test_ws23_organizations import create_org
    create_org(client, operator_headers)
    for index in range(21):
        response = client.post("/v1/staff-auth/sign-in", headers={"x-aiw-org-slug": "acme"}, json={"email": f"missing{index}@acme.example", "password": "incorrect"})
        assert response.status_code == (401 if index < 20 else 429)
    assert response.headers["retry-after"] == "60"


@pytest.mark.parametrize("failure", ["silent", "refused"])
@pytest.mark.parametrize("operation", ["route", "staff", "count"])
def test_redis_outage_refuses_request_without_retry(monkeypatch, failure, operation):
    import socket

    import redis
    from fastapi import HTTPException

    from app.core import rate_limit
    from app.services import staff_auth

    attempts = []

    def connect(connection):
        attempts.append((connection.socket_connect_timeout, connection.socket_timeout))
        if failure == "refused":
            raise ConnectionRefusedError("private endpoint")
        client.settimeout(connection.socket_timeout)
        return client

    monkeypatch.setattr(redis.Connection, "_connect", connect)
    monkeypatch.setattr(get_settings(), "redis_url", "redis://cache.invalid")
    request = _request_with_client_and_forwarded_for(direct_client="192.0.2.10", forwarded_for="")
    rate_limit.get_rate_limit_store.cache_clear()
    client, peer = socket.socketpair()
    try:
        with client, peer, pytest.raises(HTTPException) as exc:
            if operation == "route":
                rate_limit.rate_limit("test", limit=1, window_seconds=60)(request)
            elif operation == "staff":
                staff_auth.throttle(request)
            else:
                rate_limit.get_rate_limit_store().count("test")
        assert exc.value.status_code == 503
        assert exc.value.detail == {"error_code": "rate_limiter_unavailable"}
        assert len(attempts) == 1
        assert all(0 < seconds <= 0.5 for seconds in attempts[0])
    finally:
        rate_limit.get_rate_limit_store.cache_clear()
