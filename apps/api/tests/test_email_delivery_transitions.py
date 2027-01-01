from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services.email_deliveries import apply_delivery_status


STATUS_ORDER = (
    "queued",
    "sent",
    "delivery_delayed",
    "delivered",
    "opened",
    "bounced",
    "failed",
    "suppressed",
    "complained",
)
EXPECTED_TRANSITIONS = {
    "queued": (
        "queued",
        "sent",
        "delivery_delayed",
        "delivered",
        "opened",
        "bounced",
        "failed",
        "suppressed",
        "complained",
    ),
    "sent": (
        "sent",
        "sent",
        "delivery_delayed",
        "delivered",
        "opened",
        "bounced",
        "failed",
        "suppressed",
        "complained",
    ),
    "delivery_delayed": (
        "delivery_delayed",
        "delivery_delayed",
        "delivery_delayed",
        "delivered",
        "opened",
        "bounced",
        "failed",
        "suppressed",
        "complained",
    ),
    "delivered": (
        "delivered",
        "delivered",
        "delivered",
        "delivered",
        "opened",
        "bounced",
        "failed",
        "suppressed",
        "complained",
    ),
    "opened": (
        "opened",
        "opened",
        "opened",
        "opened",
        "opened",
        "bounced",
        "failed",
        "suppressed",
        "complained",
    ),
    "bounced": ("bounced",) * 9,
    "failed": ("failed",) * 9,
    "suppressed": ("suppressed",) * 9,
    "complained": ("complained",) * 9,
}


@pytest.mark.parametrize("current_status", STATUS_ORDER)
def test_email_delivery_transition_matrix_is_terminal_safe(
    current_status: str,
) -> None:
    occurred_at = datetime.now(timezone.utc)
    expected_row = EXPECTED_TRANSITIONS[current_status]

    for incoming_status, expected_status in zip(
        STATUS_ORDER,
        expected_row,
        strict=True,
    ):
        row = SimpleNamespace(
            status=current_status,
            sent_at=None,
            delivered_at=None,
            updated_at=occurred_at - timedelta(days=1),
        )

        apply_delivery_status(
            row,
            incoming_status,
            occurred_at=occurred_at,
        )

        assert row.status == expected_status
