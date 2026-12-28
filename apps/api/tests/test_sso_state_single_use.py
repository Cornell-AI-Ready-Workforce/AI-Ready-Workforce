"""Two callbacks that carry one SSO state: exactly one consumes it."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, BrokenBarrierError

from app.services import sso as sso_module
from app.services.sso import oidc as oidc_module
from test_phase_2b_2_sso import _managed_oidc_secret as _managed_oidc_secret
from test_phase_2b_2_sso import _set_sso_config


def test_concurrent_callbacks_consume_one_state_once(client, admin_headers, monkeypatch) -> None:
    _set_sso_config(client, admin_headers)
    state = sso_module.start_login(tenant_id="tenant_a")
    both_read = Barrier(2)
    original_payload = oidc_module._state_payload

    def payload_together(row):
        # A read-check-write consume lets both callbacks read the unconsumed row here.
        try:
            both_read.wait(timeout=2)
        except BrokenBarrierError:
            pass
        return original_payload(row)

    monkeypatch.setattr(oidc_module, "_state_payload", payload_together)

    def consume(_):
        try:
            return oidc_module._consume_state(state.jti, "tenant_a")
        except oidc_module.SSOError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(consume, range(2)))

    refusals = [outcome for outcome in outcomes if isinstance(outcome, str)]
    assert refusals == ["SSO state has already been used"]
