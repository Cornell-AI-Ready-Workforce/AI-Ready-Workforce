"""apps/api imports the aiw_scoring workspace package and scores one synthetic session.

The rubric, binding and Study 1 facts sheets load from the installed package. A stub
transport answers each dimension with an empty answer built from the request's own schema,
so the test makes no model call and opens no network connection.
"""

import json
import threading
from importlib.resources import files

from aiw_scoring.engine_api import (
    SessionRecords,
    check_facts,
    facts_overlay,
    load_package_binding,
    load_package_rubric,
    score_session,
    session_dimension_order,
)

from app.services.steps_smoke_transport import judge_answer

SID = "00000000-0000-4000-8000-000000000001"
BINDING = "src/aiw_research/schemas/rubrics/study1-binding.json"
SHEETS = [f"rating/facts-sheet-v1-task{task}.json" for task in (1, 2)]
START = "2026-01-01T00:00:00+00:00"


def at(second):
    return f"2026-01-01T00:{second // 60:02d}:{second % 60:02d}+00:00"


def event(position, kind, actor="system", **payload):
    return dict(
        session_id=SID,
        stream_position=position,
        event_type=kind,
        occurred_at=at(position),
        actor=actor,
        payload=payload,
    )


def records():
    """One synthetic Task 1 session: a request, one assistant turn with an edit, a submit."""
    plan = {"blocks": [{"block_type": "paragraph", "text": "Synthetic plan", "attributes": None}]}
    revised = {"blocks": [{"block_type": "paragraph", "text": "Synthetic plan v2", "attributes": None}]}
    brief = {
        "title": "Synthetic task",
        "objective": "Write the plan.",
        "primary_source": {"label": "request.md"},
        "deliverables": [{"key": "plan", "label": "Plan"}],
    }

    def revision(rid, artifact, reason, content, parent=None, number=1, second=0):
        return dict(
            session_id=SID,
            revision_id=rid,
            artifact_id=artifact,
            creation_reason=reason,
            content=content,
            parent_revision_id=parent,
            revision_number=number,
            created_at=at(second),
            metadata={},
        )

    r0, r1, r2 = (f"00000000-0000-4000-8000-00000000010{n}" for n in range(3))
    submitted = [{"deliverable_key": "plan", "artifact_id": "plan", "revision_id": r2}]
    return SessionRecords(
        session_id=SID,
        task=1,
        person_key="synthetic-person",
        sessions=[{"id": SID, "policy": {"cowork_brief": brief}}],
        events=[
            event(0, "session_started"),
            event(1, "workspace_message_appended", message_id="m1"),
            event(2, "assistant_turn_started", assistant_turn_id="t1", request_message_id="m1"),
            event(3, "assistant_changeset_prepared", assistant_turn_id="t1", changeset_id="c1"),
            event(
                4,
                "changeset_applied",
                changeset_id="c1",
                status="applied",
                revisions=[{"revision_id": r2, "artifact_id": "plan"}],
            ),
            event(5, "workspace_message_appended", message_id="a1"),
            event(6, "assistant_turn_completed", assistant_turn_id="t1"),
            event(
                600,
                "session_submitted",
                "candidate",
                source="candidate_submit",
                workspace_deliverables=submitted,
            ),
        ],
        workspace_messages=[
            dict(session_id=SID, message_id="m1", role="candidate", body="Draft the plan.", metadata={}),
            dict(session_id=SID, message_id="a1", role="assistant", body="I drafted it.", metadata={}),
        ],
        artifacts=[
            dict(session_id=SID, artifact_id="src", title="sources/request.md", status="source"),
            dict(session_id=SID, artifact_id="plan", title="plan.md", status="draft"),
        ],
        artifact_revisions=[
            revision(r0, "src", "system_seed", "Synthetic request."),
            revision(r1, "plan", "import", plan),
            revision(r2, "plan", "ai_edit", revised, r1, 2, 4),
        ],
        changesets=[dict(session_id=SID, changeset_id="c1", note="Drafted the plan.")],
        workspace_context_items=[],
    )


class StubTransport:
    """Answers every dimension with the smoke judge reply: an empty answer that fits the request's schema."""

    def __init__(self):
        self.models = []
        self.lock = threading.Lock()

    def send(self, body):
        with self.lock:
            self.models.append(json.loads(body)["model"])
        return judge_answer(body)


def test_apps_api_scores_a_synthetic_session_with_the_package_rubric():
    package = files("aiw_scoring")
    pins = {sheet: package.joinpath(sheet).read_bytes() for sheet in SHEETS}
    binding = load_package_binding(BINDING, outside_pins=pins)
    rubric = load_package_rubric("study1-draft13.json", outside_pins={}, binding=binding)
    facts = json.loads(pins[SHEETS[0]])
    check_facts(rubric, 1, facts, facts_overlay(binding))
    transport = StubTransport()

    score = score_session(
        records(),
        facts=facts,
        rubric=rubric,
        scenario_id="study1",
        transport=transport,
        model="synthetic-model",
        reasoning_effort="high",
        dimension_order=session_dimension_order(SID),
        sleep=lambda _delay: None,
        jitter="low",
        budget=None,
        control=None,
    )

    dimensions = {"description", "delegation", "discernment", "diligence"}
    assert transport.models == ["synthetic-model"] * 4
    assert all(run.failure is None for run in score.runs.values())
    assert set(score.cells) == dimensions
    # Empty answers meet no rubric item, so every dimension derives level 1.
    assert {dim: row["level"] for dim, row in score.levels.items()} == dict.fromkeys(dimensions, 1)
