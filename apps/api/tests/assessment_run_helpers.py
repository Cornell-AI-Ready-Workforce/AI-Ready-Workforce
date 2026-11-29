from app.services import (
    assessment_runs,
    assessment_runs_access,
    assessment_runs_assignment,
    assessment_runs_attempts,
    assessment_runs_invites,
    assessment_runs_lifecycle,
    assessment_runs_preflight,
    assessment_runs_records,
    assessment_runs_tokens,
)
from app.core import (
    assessment_runs_common,
)


def freeze_run_time(monkeypatch, clock):
    # The former module-wide clock patch covered all these lookup sites.
    for module in (
        assessment_runs,
        assessment_runs_access,
        assessment_runs_assignment,
        assessment_runs_attempts,
        assessment_runs_common,
        assessment_runs_invites,
        assessment_runs_lifecycle,
        assessment_runs_preflight,
        assessment_runs_records,
        assessment_runs_tokens,
    ):
        monkeypatch.setattr(module, "_now", clock)
