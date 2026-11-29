"""Browser driver and staff-side HTTP helper for scripted candidate QA.

``browser`` wraps the ``playwright-cli`` daemon and ``snapshot`` parses its
accessibility snapshots; ``scripts/candidate_workspace_qa`` drives both.
``assessment_run.request_candidate_debrief`` serves
``scripts/assessment_run_smoke.py``.
"""

from __future__ import annotations

from app.sim.snapshot import Control, Snapshot, parse_snapshot

__all__ = [
    "Control",
    "Snapshot",
    "parse_snapshot",
]
