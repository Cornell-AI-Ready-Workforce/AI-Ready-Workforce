"""SSO account linking locks only the newest audit row of its tenant."""
from app.services import sso as sso_module
from app.services.org_directory import ensure_membership, ensure_user
from test_phase_2b_2_sso import _managed_oidc_secret as _managed_oidc_secret
from test_phase_2b_2_sso import _id_token, _set_sso_config, oidc_module
from test_staff_list_batching import _reads_from


def test_invite_link_locks_one_audit_row(client, admin_headers, monkeypatch):
    _set_sso_config(client, admin_headers, auto_provision=True)
    user_id = "invite:" + "b" * 64
    ensure_user(user_id, email="user@partner.com", display_name="Invited User")
    ensure_membership(organization_id="tenant_a", user_id=user_id, role="hiring_manager")
    state = sso_module.start_login(tenant_id="tenant_a")
    monkeypatch.setattr(oidc_module, "exchange_code_for_tokens", lambda **kwargs: {"id_token": _id_token(nonce=state.nonce)})

    result, reads = _reads_from("audit_logs", lambda: sso_module.complete_login(
        jti=state.jti, code="auth-code-from-idp", tenant_id="tenant_a"))

    assert result.user_id == user_id
    tip, = [statement for statement in reads if "FOR UPDATE" in statement]
    assert " LIMIT " in tip
