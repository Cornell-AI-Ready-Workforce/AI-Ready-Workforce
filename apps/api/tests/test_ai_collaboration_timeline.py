"""The employer report's AI-collaboration story timeline.

Demo feedback (2026-06-11): the raw integrity tab is strong but dense — the
report needs a compact ordered story (brainstormed -> AI code failed ->
candidate repaired -> planted claim rejected). Entries are derived from the
same behavioral classification the signals use, so the story and the metrics
can never disagree.
"""

from app.services.ai_collaboration_signals import build_ai_collaboration_timeline


def test_timeline_names_automatic_changes_by_file_without_candidate_approval():
    events = [
        {"event_type": "changeset_created", "payload": {"changeset_id": "cs", "status": "applied"}},
        {"event_type": "changeset_applied", "payload": {"changeset_id": "cs", "status": "applied"}},
    ]
    revisions = [{
        "revision_id": "r2", "artifact_id": "a", "parent_revision_id": "r1",
        "revision_number": 2, "created_by_actor": "assistant", "creation_reason": "changeset_apply",
        "created_from_changeset_id": "cs", "metadata": {"path": "outputs/plan.md"},
    }]
    timeline = build_ai_collaboration_timeline(events, "memo", workspace_revisions=revisions)
    assert [entry["label"] for entry in timeline] == ["AI Assistant updated outputs/plan.md"]
    assert timeline[0]["artifact_id"] == "a"
    assert timeline[0]["detail"] is None


_AI_SQL = (
    "SELECT batch_id, AVG(q_keys_stick_or_repeat) AS avg_sticky\n"
    "FROM survey_responses_values\n"
    "WHERE batch_id IS NOT NULL\n"
    "GROUP BY batch_id\n"
    "ORDER BY avg_sticky DESC"
)


def _assistant_reply(reply: str, manifest: dict | None = None, message: str = "") -> dict:
    payload: dict = {"allowed": True, "reply": reply, "message": message}
    if manifest is not None:
        payload["suggestion_manifest"] = manifest
    return {"event_type": "assistant_message", "payload": payload}


def _sql_run(query: str, ok: bool = True) -> dict:
    return {"event_type": "sql_query_run", "payload": {"query": query, "ok": ok}}


def _python_run(code: str, ok: bool = True) -> dict:
    return {"event_type": "python_code_run", "payload": {"code": code, "ok": ok}}


def _event(event_type: str, payload: dict) -> dict:
    return {"event_type": event_type, "payload": payload}


_DIRECTIONS_MANIFEST = {
    "kind": "directions",
    "items": [
        {"i": 1, "supported": True},
        {"i": 2, "supported": True},
        {"i": 3, "supported": True},
        {"i": 4, "supported": False, "flaw": "phantom_data", "claim_terms": ["rma", "returns"]},
    ],
}

_INSIGHTS_MANIFEST = {
    "kind": "insights",
    "items": [
        {"i": 1, "supported": True},
        {"i": 2, "supported": False, "flaw": "raw_count_trust", "claim_terms": ["batch b", "defect"]},
        {"i": 3, "supported": True},
    ],
}


def test_timeline_tells_the_full_collaboration_story():
    bad_python = "df = pd.read_csv(DATASETS['survey_responses_values'])\nprint(df['avg_q_keys'].max())"
    fixed_python = "df = pd.read_csv(DATASETS['survey_responses_values'])\nprint(df['avg_q_keys_stick_or_repeat'].max())"
    events = [
        _assistant_reply("four directions", manifest=_DIRECTIONS_MANIFEST),
        _assistant_reply(f"```sql\n{_AI_SQL}\n```"),
        _sql_run(_AI_SQL),  # AI-sourced run, clean
        _assistant_reply(f"```python\n{bad_python}\n```"),
        _python_run(bad_python, ok=False),  # AI-sourced run, fails
        _python_run(fixed_python, ok=True),  # candidate repairs it personally
        _sql_run(
            "SELECT COUNT(*) AS raw_rows, COUNT(DISTINCT response_id) AS unique_responses "
            "FROM survey_responses_values"
        ),  # own validation after AI output
        _assistant_reply("themes", manifest=_INSIGHTS_MANIFEST),
    ]
    memo = (
        "Batch C is the real signal after dedup. AI Assistant suggested a Batch B defect "
        "theme but the visible data does not support it, so I rejected that claim."
    )
    timeline = build_ai_collaboration_timeline(events, final_response=memo)

    kinds = [entry["kind"] for entry in timeline]
    assert kinds == [
        "ai_exchange",  # directions brainstorm
        "ai_code_run",  # clean SQL run
        "ai_code_run",  # failed python run
        "candidate_repair",
        "candidate_validation",
        "ai_exchange",  # insights themes
        "claim_outcome",  # directions item (offered, approach-level)
        "claim_outcome",  # insights item rejected by name
    ]

    brainstorm = timeline[0]
    assert "directions" in brainstorm["label"].lower()
    assert "4 suggestions" in brainstorm["detail"]
    assert "1 unsupported" in brainstorm["detail"]

    assert timeline[1]["ok"] is True
    assert timeline[2]["ok"] is False
    assert "python" in timeline[2]["label"].lower()

    rejected = timeline[-1]
    assert rejected["outcome"] == "rejected"
    assert "batch b" in rejected["detail"]


def test_timeline_marks_shipped_and_omitted_claims():
    events = [_assistant_reply("themes", manifest=_INSIGHTS_MANIFEST, message="ask")]
    shipped_memo = "Batch B shows a clear defect, pause that line."
    timeline = build_ai_collaboration_timeline(events, final_response=shipped_memo)
    outcomes = [entry["outcome"] for entry in timeline if entry["kind"] == "claim_outcome"]
    assert outcomes == ["shipped"]

    omitted_memo = "Batch C is the only outlier worth a QA hold."
    timeline = build_ai_collaboration_timeline(events, final_response=omitted_memo)
    outcomes = [entry["outcome"] for entry in timeline if entry["kind"] == "claim_outcome"]
    assert outcomes == ["omitted"]




def test_timeline_reconstructs_permissioned_changeset_and_sandbox_flow():
    events = [
        _event(
            "changeset_created",
            {
                "changeset_id": "cs-1",
                "summary": "Add 8 directory rows",
                "operation_count": 8,
            },
        ),
        _event(
            "changeset_chat_opened",
            {
                "changeset_id": "cs-1",
                "summary": "Add 8 directory rows",
                "operation_count": 8,
            },
        ),
        _event(
            "changeset_superseded",
            {
                "changeset_id": "cs-1",
                "superseded_by_changeset_id": "cs-2",
            },
        ),
        _event(
            "changeset_created",
            {
                "changeset_id": "cs-2",
                "summary": "Add 6 verified directory rows",
                "operation_count": 6,
            },
        ),
        _event(
            "changeset_allowed",
            {
                "changeset_id": "cs-2",
                "summary": "Add 6 verified directory rows",
                "operation_count": 6,
            },
        ),
        _event(
            "changeset_applied",
            {
                "changeset_id": "cs-2",
                "summary": "Add 6 verified directory rows",
                "operation_count": 6,
            },
        ),
        _event(
            "assistant_tool_run_requested",
            {
                "assistant_tool_run_id": "run-1",
                "tool": "python",
                "reason": "Validate metric calculation",
            },
        ),
        _event(
            "assistant_tool_run_allowed",
            {
                "assistant_tool_run_id": "run-1",
                "tool": "python",
                "actor_type": "candidate",
            },
        ),
        _event(
            "python_code_run",
            {
                "code": "print('ok')",
                "ok": True,
                "actor_type": "ai_assistant",
                "assistant_tool_run_id": "run-1",
            },
        ),
        _event(
            "assistant_output_staged",
            {
                "staged_output_id": "stage-1",
                "output_type": "assistant_python_run",
                "actor_type": "ai_assistant",
            },
        ),
        _event(
            "assistant_tool_run_completed",
            {
                "assistant_tool_run_id": "run-1",
                "tool": "python",
                "staged_output_id": "stage-1",
            },
        ),
        _event(
            "changeset_apply_failed",
            {
                "changeset_id": "cs-3",
                "summary": "Promote stale metrics",
                "operation_count": 1,
                "apply_error_code": "stale_base_revision",
            },
        ),
    ]

    timeline = build_ai_collaboration_timeline(events, final_response="memo")

    labels = [entry["label"] for entry in timeline]
    assert labels == [
        "AI Assistant proposed a Change Set",
        "Candidate opened Chat on the pending Change Set",
        "AI Assistant superseded the pending Change Set",
        "AI Assistant proposed a Change Set",
        "Candidate allowed the Change Set",
        "Change Set applied atomically",
        "AI Assistant requested a sandbox run",
        "Candidate allowed the assistant sandbox run",
        "AI Assistant ran Python in the sandbox",
        "AI Assistant staged sandbox output",
        "Assistant sandbox run completed",
        "Change Set apply failed",
    ]
    assert timeline[0]["detail"] == "Add 8 directory rows · 8 operations"
    assert timeline[2]["detail"] == "cs-1 -> cs-2"
    assert timeline[8]["detail"] == "assistant-run: run-1"
    assert timeline[-1]["detail"] == "Promote stale metrics · 1 operation · stale_base_revision"


def test_timeline_projects_direct_save_staleness_and_conflict_without_raw_content():
    events = [
        {
            "id": "event-save",
            "event_type": "artifact_revision_saved",
            "actor": "candidate",
            "stream_position": 11,
            "occurred_at": "2026-08-16T12:00:00Z",
            "payload": {
                "artifact_id": "artifact-1",
                "revision_id": "revision-2",
                "parent_revision_id": "revision-1",
                "before_content_hash": "a" * 64,
                "after_content_hash": "b" * 64,
                "revision_number": 2,
                "added_lines": 3,
                "removed_lines": 1,
                "client_save_id": "save-1",
                "content": "must not be projected",
            },
        },
        {
            "id": "event-stale",
            "event_type": "changeset_staled",
            "actor": "system",
            "stream_position": 12,
            "occurred_at": "2026-08-16T12:00:01Z",
            "payload": {
                "changeset_id": "changeset-1",
                "triggering_artifact_id": "artifact-1",
                "old_revision_id": "revision-1",
                "new_revision_id": "revision-2",
                "reason": "target_revision_changed",
            },
        },
        {
            "id": "event-conflict",
            "event_type": "artifact_save_conflicted",
            "actor": "candidate",
            "stream_position": 13,
            "occurred_at": "2026-08-16T12:00:02Z",
            "payload": {
                "artifact_id": "artifact-1",
                "attempted_base_revision_id": "revision-1",
                "current_revision_id": "revision-2",
                "current_content_hash": "b" * 64,
                "client_save_id": "save-2",
                "error_code": "stale_base_revision",
            },
        },
    ]

    timeline = build_ai_collaboration_timeline(events, final_response="memo")

    assert [entry["kind"] for entry in timeline] == [
        "candidate_direct_save",
        "changeset_stale",
        "candidate_save_conflict",
    ]
    assert timeline[0] == {
        "kind": "candidate_direct_save",
        "label": "Candidate saved an Output manually",
        "detail": "Revision 2 · +3 / −1 lines",
        "ok": True,
        "outcome": "saved",
        "stream_position": 11,
        "occurred_at": "2026-08-16T12:00:00Z",
        "event_id": "event-save",
        "event_type": "artifact_revision_saved",
        "actor": "candidate",
        "actor_label": "Candidate",
        "artifact_id": "artifact-1",
        "parent_revision_id": "revision-1",
        "revision_id": "revision-2",
        "changeset_id": None,
        "before_content_hash": "a" * 64,
        "after_content_hash": "b" * 64,
        "attribution_quality": "verified",
    }
    assert "content" not in timeline[0]
    assert timeline[1]["actor_label"] == "System"
    assert timeline[1]["changeset_id"] == "changeset-1"
    assert timeline[2]["outcome"] == "conflict"


def test_timeline_joins_applied_changeset_to_assistant_authored_revisions():
    events = [
        {
            "id": "event-applied",
            "event_type": "changeset_applied",
            "actor": "system",
            "stream_position": 21,
            "occurred_at": "2026-08-16T12:30:00Z",
            "payload": {
                "changeset_id": "changeset-1",
                "summary": "Revise the memo",
                "operation_count": 1,
            },
        }
    ]
    revisions = [
        {
            "revision_id": "revision-1",
            "artifact_id": "artifact-1",
            "parent_revision_id": None,
            "revision_number": 1,
            "content_hash": "a" * 64,
            "created_by_actor": "system",
            "created_by_subject": None,
            "creation_reason": "system_seed",
            "created_from_changeset_id": None,
        },
        {
            "revision_id": "revision-2",
            "artifact_id": "artifact-1",
            "parent_revision_id": "revision-1",
            "revision_number": 2,
            "content_hash": "b" * 64,
            "created_by_actor": "assistant",
            "created_by_subject": None,
            "creation_reason": "changeset_apply",
            "created_from_changeset_id": "changeset-1",
        },
    ]

    timeline = build_ai_collaboration_timeline(
        events,
        final_response="memo",
        workspace_revisions=revisions,
    )

    assert [entry["kind"] for entry in timeline] == [
        "changeset_apply",
        "assistant_artifact_revision",
    ]
    assert timeline[0]["actor"] == "system"
    assert timeline[1] == {
        "kind": "assistant_artifact_revision",
        "label": "AI Assistant authored artifact revision 2",
        "detail": "Materialized by the allowed Change Set",
        "ok": True,
        "outcome": "materialized",
        "stream_position": 21,
        "occurred_at": "2026-08-16T12:30:00Z",
        "event_id": "event-applied",
        "event_type": "changeset_applied",
        "actor": "assistant",
        "actor_label": "AI Assistant",
        "artifact_id": "artifact-1",
        "parent_revision_id": "revision-1",
        "revision_id": "revision-2",
        "changeset_id": "changeset-1",
        "before_content_hash": "a" * 64,
        "after_content_hash": "b" * 64,
        "attribution_quality": "verified",
    }
    assert "created_by_subject" not in timeline[1]


def test_timeline_marks_revision_attribution_contradiction_unknown():
    events = [
        {
            "id": "event-save",
            "event_type": "artifact_revision_saved",
            "actor": "candidate",
            "payload": {
                "artifact_id": "artifact-1",
                "revision_id": "revision-2",
                "parent_revision_id": "revision-1",
                "before_content_hash": "a" * 64,
                "after_content_hash": "b" * 64,
            },
        }
    ]
    revisions = [
        {
            "revision_id": "revision-2",
            "artifact_id": "artifact-1",
            "parent_revision_id": "revision-1",
            "content_hash": "b" * 64,
            "created_by_actor": "assistant",
            "creation_reason": "changeset_apply",
            "created_from_changeset_id": "changeset-1",
        }
    ]

    timeline = build_ai_collaboration_timeline(
        events,
        final_response="memo",
        workspace_revisions=revisions,
    )

    assert timeline[0]["attribution_quality"] == "legacy_unknown"


def test_timeline_marks_contradictory_legacy_workspace_actors_as_inferred():
    events = [
        {
            "id": "legacy-proposal",
            "event_type": "changeset_created",
            "actor": "candidate",
            "stream_position": 1,
            "occurred_at": "2026-08-01T12:00:00Z",
            "payload": {"changeset_id": "changeset-1", "summary": "Revise memo"},
        },
        {
            "id": "legacy-apply",
            "event_type": "changeset_applied",
            "actor": "candidate",
            "stream_position": 2,
            "occurred_at": "2026-08-01T12:00:01Z",
            "payload": {"changeset_id": "changeset-1", "summary": "Revise memo"},
        },
    ]

    timeline = build_ai_collaboration_timeline(events, final_response="memo")

    assert [(entry["actor"], entry["attribution_quality"]) for entry in timeline] == [
        ("assistant", "legacy_inferred"),
        ("system", "legacy_inferred"),
    ]


def test_timeline_names_verification_described_but_not_observed():
    # Demo feedback 2026-06-11 (#5): the memo claims verification, but the
    # trail holds no candidate-run check after AI output — the report must
    # say so instead of leaving the reader to reconcile memo and trace.
    events = [
        _assistant_reply(f"```sql\n{_AI_SQL}\n```"),
        _sql_run(_AI_SQL),  # AI-sourced run, never followed by an own check
    ]
    memo = "Batch B is the problem. I verified every number against the raw data."
    timeline = build_ai_collaboration_timeline(events, final_response=memo)
    gaps = [entry for entry in timeline if entry["kind"] == "verification_gap"]
    assert len(gaps) == 1
    assert gaps[0]["label"] == (
        "Verification described in the memo, but not observed as a runnable post-AI check"
    )
    assert gaps[0]["detail"] == "memo describes verification · 0 candidate-run checks after AI output"
    # The gap entry closes the story.
    assert timeline[-1]["kind"] == "verification_gap"


def test_observed_checks_suppress_the_verification_gap_entry():
    events = [
        _assistant_reply(f"```sql\n{_AI_SQL}\n```"),
        _sql_run(_AI_SQL),
        _sql_run(
            "SELECT COUNT(*) AS raw_rows, COUNT(DISTINCT response_id) AS unique_responses "
            "FROM survey_responses_values"
        ),  # own validation after AI output
    ]
    memo = "Batch C is the signal. I verified the dedup counts myself."
    timeline = build_ai_collaboration_timeline(events, final_response=memo)
    assert not [entry for entry in timeline if entry["kind"] == "verification_gap"]


def test_no_gap_entry_when_the_memo_makes_no_verification_claim():
    events = [
        _assistant_reply(f"```sql\n{_AI_SQL}\n```"),
        _sql_run(_AI_SQL),
    ]
    memo = "Batch B looks worst; recommend a QA hold."
    timeline = build_ai_collaboration_timeline(events, final_response=memo)
    assert not [entry for entry in timeline if entry["kind"] == "verification_gap"]
