"""Browser driver and staff-side HTTP helper for scripted candidate QA.

``browser`` wraps the ``playwright-cli`` daemon and ``snapshot`` parses its
accessibility snapshots; ``scripts/candidate_workspace_qa`` drives both.
``assessment_run.request_candidate_debrief`` serves
``scripts/assessment_run_smoke.py``.
"""

