"""Platform-authored starter prompts: the frontend starter and the Study 1 starter that scoring still rejects."""

from __future__ import annotations

from pathlib import Path

from app.services.platform_prompts import PLATFORM_AUTHORED_PROMPTS


def test_the_frontend_sends_the_current_starter_and_the_study_1_starter_stays_listed():
    frontend = Path("apps/app/components/candidate/cowork/cowork-workspace.tsx").read_text()

    assert PLATFORM_AUTHORED_PROMPTS == [
        "Read every source file and briefly describe each one in 1-2 sentences",
        "Briefly describe each attached source in 1-2 sentences",
    ]
    assert f'STARTING_PROMPT_SUGGESTION =\n  "{PLATFORM_AUTHORED_PROMPTS[-1]}"' in frontend
