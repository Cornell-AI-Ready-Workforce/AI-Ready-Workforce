from __future__ import annotations

import pytest

from app.services.email_operator_errors import (
    operator_safe_email_error_detail,
)


@pytest.mark.parametrize(
    ("error_code", "expected"),
    [
        (
            "email_config",
            "Email delivery is currently unavailable. "
            "Check the email delivery configuration and retry.",
        ),
    ],
)
def test_email_error_codes_map_to_stable_operator_details(
    error_code: str,
    expected: str,
) -> None:
    assert (
        operator_safe_email_error_detail(
            "Resend backend-only provider detail",
            error_code=error_code,
        )
        == expected
    )


@pytest.mark.parametrize(
    ("terminal", "expected"),
    [
        (
            False,
            "Email delivery is delayed and will retry automatically.",
        ),
        (
            True,
            "Email delivery failed and will not retry. "
            "Review the invitation details and start a new send after "
            "correcting the issue.",
        ),
    ],
)
def test_concurrent_idempotency_uses_retryable_guidance_until_exhausted(
    terminal: bool,
    expected: str,
) -> None:
    assert (
        operator_safe_email_error_detail(
            "Resend concurrent_idempotent_requests",
            error_class="idempotency_concurrent",
            terminal=terminal,
        )
        == expected
    )
