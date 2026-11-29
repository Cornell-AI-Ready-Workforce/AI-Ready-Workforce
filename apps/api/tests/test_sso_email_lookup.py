"""_user_id_for_email backs the SSO auto-provision collision check: it maps an
IdP-asserted email to an existing platform user so a second account can't claim
an email already in use. It previously materialized and linear-scanned the whole
users table on every SSO login; it now issues an indexed lookup. These tests
pin the lookup contract (case/whitespace-insensitive match, global scope) so the
refactor is behavior-preserving.
"""

from __future__ import annotations

from app.services.org_directory import ensure_user
from app.services.sso.oidc import _user_id_for_email


def test_user_id_for_email_matches_case_and_whitespace_insensitively(client):
    ensure_user("user-alpha", email="Alice@Example.COM", display_name="Alice")
    assert _user_id_for_email("alice@example.com") == "user-alpha"
    assert _user_id_for_email("  ALICE@EXAMPLE.COM  ") == "user-alpha"


def test_user_id_for_email_returns_none_when_absent(client):
    ensure_user("user-present", email="present@example.com")
    assert _user_id_for_email("nobody@example.com") is None


def test_user_id_for_email_distinguishes_users(client):
    ensure_user("user-a", email="a@example.com")
    ensure_user("user-b", email="b@example.com")
    assert _user_id_for_email("a@example.com") == "user-a"
    assert _user_id_for_email("b@example.com") == "user-b"
