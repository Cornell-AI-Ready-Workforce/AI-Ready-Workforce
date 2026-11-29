"""The participants the internal-testing seed creates in the populated run."""

from __future__ import annotations

from typing import NamedTuple


class ParticipantSpec(NamedTuple):
    key: str
    label: str
    email: str
    fixture_state: str
    unit: str | None = None
    role: str | None = None


def participant_specs() -> tuple[ParticipantSpec, ...]:
    # L539: the seed writes no scores. These eleven keep their "scored" identities so a re-seed
    # finds them, and they stay submitted.
    scored = tuple(
        ParticipantSpec(
            key=f"scored_{index:02d}",
            label=f"IT Synthetic Scored {index:02d}",
            email=f"it-scored-{index:02d}@example.test",
            fixture_state="submitted",
            unit=(
                "Research Operations"
                if index <= 6
                else "Finance Operations"
                if index <= 10
                else None
            ),
            role=(
                "Operations Analyst"
                if index <= 6
                else "Finance Coordinator"
                if index <= 10
                else None
            ),
        )
        for index in range(1, 12)
    )
    return scored + (
        ParticipantSpec(
            key="unlaunched",
            label="IT Synthetic Unlaunched",
            email="it-unlaunched@example.test",
            fixture_state="unlaunched",
        ),
        ParticipantSpec(
            key="preflight_pending",
            label="IT Synthetic Preflight Pending",
            email="it-preflight-pending@example.test",
            fixture_state="preflight_pending",
        ),
        ParticipantSpec(
            key="submitted_pending",
            label="IT Synthetic Submitted Pending",
            email="it-submitted-pending@example.test",
            fixture_state="submitted_pending",
            unit="Research Operations",
            role="Operations Analyst",
        ),
        ParticipantSpec(
            key="revoked",
            label="IT Synthetic Revoked",
            email="it-revoked@example.test",
            fixture_state="revoked",
        ),
    )
