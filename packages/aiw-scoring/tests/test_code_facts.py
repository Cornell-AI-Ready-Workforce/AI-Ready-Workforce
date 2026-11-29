"""Event ordering, packet ids, and abstentions using synthetic records only."""

from datetime import UTC, datetime, timedelta

from aiw_scoring.packets import Trace

START = datetime(2026, 10, 28, tzinfo=UTC)
BRIEF = [{"key": "plan", "label": "Plan"}]
FACTS = {"sources": [{"id": "policy", "title": "sources/Policy"}]}
SEED = "10000000-0000-4000-8000-000000000001"


def event(kind, position, actor="candidate", **payload):
    return {
        "event_type": kind,
        "stream_position": position,
        "occurred_at": (START + timedelta(seconds=position)).isoformat(),
        "actor": actor,
        "payload": payload,
    }


def synthetic(*extra):
    revisions = {
        "source-r": {
            "revision_id": "source-r",
            "artifact_id": "source",
            "creation_reason": "system_seed",
            "content": "Synthetic policy.",
        },
        SEED: {
            "revision_id": SEED,
            "artifact_id": "plan",
            "creation_reason": "import",
            "content": "Synthetic plan.",
        },
    }
    for i in (1, 2):
        revisions[f"ai-r{i}"] = {
            "revision_id": f"ai-r{i}",
            "artifact_id": "plan",
            "creation_reason": "changeset_apply",
            "content": f"Synthetic revision {i}.",
            "parent_revision_id": SEED,
            "revision_number": i + 1,
            "created_at": (START + timedelta(seconds=10 * i)).isoformat(),
        }
    return Trace(
        session={
            "policy": {
                "cowork_brief": {"deliverables": BRIEF, "primary_source": {"label": "Policy"}}
            }
        },
        events=sorted(
            [
                event("session_started", 0),
                event(
                    "workspace_deliverable_selection_changed",
                    1,
                    "system",
                    deliverable_key="plan",
                    artifact_id="plan",
                ),
                event("workspace_message_appended", 3, message_id="chat"),
                *[
                    event(
                        "changeset_applied",
                        10 * i,
                        "system",
                        status="applied",
                        changeset_id=f"change{i}",
                        revisions=[{"artifact_id": "plan", "revision_id": f"ai-r{i}"}],
                    )
                    for i in (1, 2)
                ],
                *extra,
                event(
                    "session_submitted",
                    30,
                    source="candidate_submit",
                    workspace_deliverables=[
                        {"deliverable_key": "plan", "artifact_id": "plan", "revision_id": "ai-r2"}
                    ],
                ),
            ],
            key=lambda e: e["stream_position"],
        ),
        messages={
            "chat": {"role": "assistant", "body": "Synthetic chat before output.", "metadata": {}}
        },
        artifacts={
            "source": {"artifact_id": "source", "title": "sources/Policy", "status": "source"},
            "plan": {"artifact_id": "plan", "title": "Plan", "status": "active"},
        },
        revisions=revisions,
        changesets={f"change{i}": {"note": ""} for i in (1, 2)},
    )
