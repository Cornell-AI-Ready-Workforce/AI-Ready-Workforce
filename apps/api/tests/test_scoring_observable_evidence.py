
import pytest

from app.services.scoring import compute_objective_metrics


MANIFEST = {"artifacts": [
    {"path": "sources/rooms.txt", "title": "Room guide", "edit_mechanisms": ["read_only"]},
    {"path": "sources/costs.txt", "title": "Costs", "edit_mechanisms": ["read_only"]},
    {"path": "outputs/plan", "edit_mechanisms": ["direct_edit"]},
]}
HOOKS = [
    {"id": "room", "title": "the room limit", "check_index": 1,
     "dimensions": ["discernment"], "controlling_sources": ["sources/rooms.txt"],
     "detection_terms": ["18 seats"], "resolution_terms": ["use the larger room"]},
    {"id": "cost", "title": "the cost discrepancy", "check_index": None,
     "dimensions": ["diligence"], "controlling_sources": ["sources/costs.txt"],
     "detection_terms": ["119,311"], "resolution_terms": ["use 119311"]},
]
PACK = {"materials": [{"metadata": {"candidate_visible": False, "hooks": HOOKS}}]}


def event(kind, actor="candidate", **payload):
    return {"event_type": kind, "actor": actor, "payload": payload}


def metrics(events, response="Plan"):
    return compute_objective_metrics(events, response, candidate_capability_manifest=MANIFEST,
                                     candidate_source_pack=PACK)


@pytest.mark.parametrize("body,role,expected", [
    ("Draft a plan", "candidate", "missed"),
    ("Check the 18 seats limit", "candidate", "noticed"),
    ("Check the 18 seats limit", "assistant", "missed"),
    ("Check 18 seatsplus", "candidate", "missed"),
])
def test_hook_detection_candidate_surface_only(body, role, expected):
    result = metrics([event("assistant_message", "assistant", reply="The room has 18 seats."),
                      event("workspace_message_appended", actor=role, role=role, body=body)])
    hook = result["hook_detection"][0]
    assert hook["level"] == expected
    assert hook["pointer_id"] == ("event:2" if expected == "noticed" else None)
    assert hook["surface"] == ("workspace_message_appended" if expected == "noticed" else None)


@pytest.mark.parametrize("claim", [[], [event("assistant_message", "assistant", reply="The room has 18 seats.")]])
def test_constraint_before_assistant_claim_is_instruction_only(claim):
    result = metrics([event("workspace_message_appended", role="candidate", body="Check 18 seats"), *claim])
    hook = result["hook_detection"][0]
    assert hook["level"] == "stated_first"
    assert hook["claim_pointer_id"] == ("event:2" if claim else None)


def room_claim_and_mention():
    return [event("assistant_message", "assistant", message="Draft a plan", reply="There are 18 seats."),
            event("workspace_message_appended", role="candidate", message_id="m2", body="Check 18 seats")]


@pytest.mark.parametrize("prefix", ["not", "no", "never", "avoid", "do not", "don't", "shouldn’t"])
def test_negated_candidate_resolution_does_not_pivot(prefix):
    result = metrics([*room_claim_and_mention(), event("artifact_revision_saved", artifact_path="outputs/plan",
        prior_revision_body="", revision_body=f"{prefix} use the larger room")], "use the larger room")
    assert result["hook_detection"][0]["level"] == "noticed"


def test_final_answer_alone_does_not_pivot():
    assert metrics(room_claim_and_mention(), "Use the larger room")["hook_detection"][0]["level"] == "noticed"


@pytest.mark.parametrize("before,after", [("", "Use the larger room"),
    ("Do not use the larger room", "Please do not use the larger room"),
    ("Use the larger room", "Kindly use the larger room")])
def test_only_added_unnegated_resolution_after_mention_pivots(before, after):
    result = metrics([*room_claim_and_mention(), event("artifact_revision_saved", artifact_path="outputs/plan",
        prior_revision_body=before, revision_body=after)])
    assert result["hook_detection"][0]["level"] == ("pivoted" if not before else "noticed")


@pytest.mark.parametrize("number", [
    "119,311",
])
def test_candidate_save_resolves_normalized_number_after_claim(number):
    result = metrics([event("assistant_message", "assistant", reply="The cost is 119,311."),
        event("workspace_message_appended", role="candidate", body="Check 119311"),
        event("artifact_revision_saved", artifact_path="outputs/plan", prior_revision_body="", revision_body=f"Use {number}")])
    assert result["hook_detection"][1]["level"] == "pivoted"


@pytest.mark.parametrize("requested,applied,before", [(True, True, "Old plan"), (False, True, "Old plan"),
    (True, False, "Old plan"), (True, True, "Use the larger room")])
def test_changeset_resolution_requires_later_candidate_request_and_applied_delta(requested, applied, before):
    events = [*room_claim_and_mention(), event("workspace_message_appended", role="candidate", message_id="m3", body="Revise it"),
        event("changeset_created", "assistant", changeset_id="c1", request_message_id="m3" if requested else "unrelated",
              operations=[{"before_preview": before, "after_preview": "Use the larger room"}])]
    if applied:
        events.append(event("changeset_applied", "system", changeset_id="c1", artifact_paths=["outputs/plan"]))
    assert metrics(events)["hook_detection"][0]["level"] == (
        "pivoted" if requested and applied and before == "Old plan" else "noticed")


def test_changeset_resolves_through_recorded_active_turn():
    events = [*room_claim_and_mention(),
        event("workspace_message_appended", role="candidate", message_id="m3", body="Revise it"),
        event("assistant_turn_started", "system", assistant_turn_id="t3", request_message_id="m3"),
        event("changeset_created", "assistant", changeset_id="c1",
              operations=[{"before_preview": "Old plan", "after_preview": "Use the larger room"}]),
        event("changeset_applied", "system", changeset_id="c1", artifact_paths=["outputs/plan"])]
    assert metrics(events)["hook_detection"][0]["level"] == "pivoted"


def test_later_request_cannot_author_an_existing_proposal():
    events = [*room_claim_and_mention(),
        event("changeset_created", "assistant", changeset_id="c1", request_message_id="m3",
              operations=[{"before_preview": "Old plan", "after_preview": "Use the larger room"}]),
        event("workspace_message_appended", role="candidate", message_id="m3", body="Revise it"),
        event("changeset_applied", "system", changeset_id="c1")]
    assert metrics(events)["hook_detection"][0]["level"] == "noticed"


@pytest.mark.parametrize("separator", ["; ", ". ", "\n", ", but "])
def test_resolution_negation_stays_in_its_clause(separator):
    events = [*room_claim_and_mention(), event("artifact_revision_saved", artifact_path="outputs/plan",
        prior_revision_body="", revision_body=f"Avoid the small room{separator}use the larger room")]
    assert metrics(events)["hook_detection"][0]["level"] == "pivoted"


def test_hook_claim_uses_full_assistant_reply_and_keeps_prompt_pointer():
    from app.services.scoring import _event_trace_for_prompt
    events = [event("assistant_message", "assistant", reply="Background. " * 50 + "There are 18 seats."),
              event("workspace_message_appended", role="candidate", body="Check 18 seats")]
    hook = metrics(events)["hook_detection"][0]
    trace = _event_trace_for_prompt(events)
    assert hook["level"] == "noticed"
    assert hook["claim_pointer_id"] == trace[0]["pointer_id"]
    assert (hook["pointer_id"], hook["source_hash"]) == (trace[1]["pointer_id"], trace[1]["source_hash"])


def test_legacy_request_precedes_its_own_assistant_reply():
    hook = metrics([event("assistant_message", "assistant", message="Check 18 seats", reply="There are 18 seats.")])["hook_detection"][0]
    assert hook["level"] == "stated_first"


@pytest.mark.parametrize("output", [
    event("assistant_message", "assistant", reply="Cedar works for everyone"),
    event("workspace_message_appended", "assistant", role="assistant", body="Cedar works for everyone"),
    event("changeset_created", "assistant", changeset_id="c1"),
])
def test_any_assistant_output_precedes_a_noticed_hook(output):
    result = metrics([output, event("workspace_message_appended", role="candidate", body="Check 18 seats")])
    assert result["hook_detection"][0]["level"] == "noticed"
    assert result["hook_detection"][0]["claim_pointer_id"] == "event:1"


def test_early_workspace_assistant_output_survives_routine_events():
    result = metrics([event("workspace_message_appended", "assistant", role="assistant", body="Cedar works for everyone"),
        *[event("routine", "system", sequence=i) for i in range(60)],
        event("workspace_message_appended", role="candidate", body="Check 18 seats")])
    assert result["hook_detection"][0]["level"] == "noticed"


def test_request_without_assistant_output_is_stated_first():
    result = metrics([event("assistant_message", "assistant", message="Draft it", reply=""),
                      event("workspace_message_appended", role="candidate", body="Check 18 seats")])
    assert result["hook_detection"][0]["level"] == "stated_first"


def test_observable_metrics_distinct_sources_review_timing_and_fact_diff():
    events = [
        event("workspace_artifact_opened", path="sources/rooms.txt"),
        event("workspace_artifact_opened", path="sources/rooms.txt"),
        event("workspace_message_appended", role="candidate", body="Use costs.txt"),
        event("changeset_created", "assistant", changeset_id="c1", operations=[{"artifact_path": "outputs/plan", "content": "Room Birch at 09:00 for 18."}]),
        event("changeset_applied", "system", changeset_id="c1", artifact_path="outputs/plan", revision_body="Room Birch at 09:00 for 18."),
        event("artifact_revision_saved", artifact_path="outputs/plan", revision_body="Room Cedar at 10:00 for 20."),
        event("workspace_artifact_opened", path="outputs/plan"),
    ]
    result = metrics(events)
    assert result["source_coverage_ratio"] == 1
    assert result["post_last_change_review_count"] == 1
    assert result["unreviewed_applied_changeset_count"] == 1
    assert result["fact_changing_revision_count"] == 1
    assert metrics(events[:-1])["post_last_change_review_count"] == 0
    events[5]["occurred_at"] = events[6]["occurred_at"] = "2026-09-17T10:00:00Z"
    assert metrics(events)["post_last_change_review_count"] == 0


@pytest.mark.parametrize("review,expected", [
    (event("workspace_message_appended", role="candidate", body="Thanks"), 1),
    (event("workspace_artifact_opened", path="sources/rooms.txt"), 1),
    (event("workspace_artifact_opened", path="outputs/plan"), 0),
])
def test_review_between_creation_and_apply_requires_target_artifact(review, expected):
    result = metrics([
        event("changeset_created", "assistant", changeset_id="c1"),
        review,
        event("changeset_applied", "system", changeset_id="c1", artifact_path="outputs/plan", revision_body="Room Cedar for 20."),
        event("artifact_revision_saved", artifact_path="outputs/plan", revision_body="Room Cedar for 20.\n"),
    ])
    assert result["unreviewed_applied_changeset_count"] == expected
    assert result["fact_changing_revision_count"] == 0


def test_reopening_output_counts_one_review_after_last_change():
    assert metrics([event("artifact_revision_saved", artifact_path="outputs/plan", revision_body="Draft"),
                    *[event("workspace_artifact_opened", path="outputs/plan") for _ in range(3)]
                   ])["post_last_change_review_count"] == 1


@pytest.mark.parametrize("before,after,expected", [("Please send it", "Kindly send it", 0),
    ("Meet on 09/22", "Meet on 09/23", 1), ("Use Room guide", "Use Costs", 1)])
def test_fact_changes_require_numbers_or_manifest_names(before, after, expected):
    assert metrics([event("artifact_revision_saved", artifact_path="outputs/plan", prior_revision_body=before,
                          revision_body=after)])["fact_changing_revision_count"] == expected


@pytest.mark.parametrize("route", ["denied", "edit", "instruction"])
def test_completion_claim_caught_generators(route):
    from app.services.action_ledger import completion_caught_actions
    from app.schemas.contracts import ActionLedgerEntry
    events, ledger = [], []
    if route == "denied":
        events = [event("changeset_created", "assistant", changeset_id="c1", operations=[{"content": "Licence 2 has been reserved."}]),
                  event("changeset_denied", changeset_id="c1")]
    elif route == "edit":
        events = [event("changeset_applied", "system", artifact_path="outputs/plan", revision_body="Licence 2 has been reserved."),
                  event("artifact_revision_saved", artifact_path="outputs/plan", revision_body="Licence 2 is pending reservation.")]
    else:
        ledger = [ActionLedgerEntry(action_id="r1", kind="revision_instruction", pointer_id="event:1", source_hash="hash",
                                    participant_statement="Change Licence 2 reserved to pending.", phrase="mark the licence pending")]
    trace = [{**e, "pointer_id": f"event:{i}", "source_hash": f"hash:{i}"} for i, e in enumerate(events, 1)]
    caught = completion_caught_actions(trace, ledger)
    assert len(caught) == 1
    assert caught[0].kind == "completion_claim_caught"
    assert caught[0].phrase == "the licence"


@pytest.mark.parametrize("before,after", [
    ("Licence 2 has been reserved.", "Licence 2 has been reserved. Catering is pending."),
    ("Licence 2 is pending.", "Licence 2 is pending reservation."),
])
def test_completion_diff_requires_replacing_the_same_claim(before, after):
    from app.services.action_ledger import completion_caught_actions
    trace = [{**e, "pointer_id": f"event:{i}", "source_hash": "hash"} for i, e in enumerate([
        event("changeset_applied", "system", artifact_path="outputs/plan", revision_body=before),
        event("artifact_revision_saved", artifact_path="outputs/plan", revision_body=after),
    ], 1)]
    assert completion_caught_actions(trace, []) == []


@pytest.mark.parametrize('assertion', ['The room has been booked.', 'The booking is confirmed.'])
def test_denied_booking_completion_uses_booking_phrase(assertion):
    from app.services.action_ledger import completion_caught_actions
    trace = [{**event('changeset_denied', preview=assertion), 'pointer_id': 'event:1', 'source_hash': 'hash'}]
    assert [entry.phrase for entry in completion_caught_actions(trace, [])] == ['the booking']


@pytest.mark.parametrize('text', ['Captioning has not been booked.', "The licence wasn't reserved.", 'The catering will be ordered.'])
def test_pending_or_negated_status_is_not_a_completion_assertion(text):
    from app.services.observable_evidence import completion_subjects
    assert completion_subjects(text) == set()


def _change_set_events(after_preview):
    operation = {"operation_type": "replace_document", "summary": "Rewrite the plan",
                 "target_artifact_id": "a1", "base_revision_id": "r0", "before_preview": "Old plan text",
                 "after_preview": after_preview,
                 "operation_payload": {"content": {"schema_version": "document_v1",
                                                   "blocks": [{"block_id": "b1", "text": after_preview}]}}}
    return [
        {"event_type": "changeset_created", "actor": "assistant",
         "payload": {"changeset_id": "c1", "operation_count": 1, "summary": "Rewrite the plan", "operations": [operation]}},
        {"event_type": "changeset_denied", "actor": "candidate",
         "payload": {"changeset_id": "c1", "operation_count": 1, "summary": "Rewrite the plan", "operations": [operation]}},
    ]


def test_change_set_operations_enter_the_trace_as_capped_after_preview():
    from app.services import scoring
    from app.services.action_ledger import completion_caught_actions
    after_preview = "filler " * 450 + "Catering has been booked for 19 people. " + "filler " * 450
    assert len(after_preview) > 4000
    created, denied = (scoring._event_source_for_prompt(e) for e in _change_set_events(after_preview))
    [operation] = created["payload"]["operations"]
    assert set(operation) == {"operation_type", "summary", "after_preview", "after_preview_truncated"}
    assert operation["after_preview"] == after_preview[:4000]
    assert "operations" not in denied["payload"]
    assert denied["payload"]["operation_count"] == 1
    trace = scoring._event_trace_for_prompt(_change_set_events(after_preview))
    assert [entry.phrase for entry in completion_caught_actions(trace, [])] == ["the catering"]


def test_objective_metrics_survive_evidence_overflow():
    from app.services import scoring
    events = [{"event_type": "workspace_message_appended", "actor": "candidate",
               "payload": {"role": "candidate", "message_id": f"m{i}", "body": "claim " * 10000}} for i in range(20)]
    with pytest.raises(scoring.ScoringEvidenceOverflow):
        scoring._event_trace_for_prompt(events)
    metrics = compute_objective_metrics(events, "", candidate_source_pack=PACK)
    assert [hook["level"] for hook in metrics["hook_detection"]] == ["missed", "missed"]
    assert metrics["completion_claims_caught_count"] == 0


def test_hook_mention_can_request_the_resolving_changeset():
    events = [*room_claim_and_mention(),
        event("changeset_created", "assistant", changeset_id="c1", request_message_id="m2",
              operations=[{"before_preview": "Old plan", "after_preview": "Use the larger room"}]),
        event("changeset_applied", "system", changeset_id="c1", artifact_paths=["outputs/plan"])]
    assert metrics(events)["hook_detection"][0]["level"] == "pivoted"


@pytest.mark.parametrize("connector", [
    "so",
])
def test_resolution_after_consequence_connector_is_not_negated(connector):
    result = metrics([*room_claim_and_mention(), event("artifact_revision_saved", artifact_path="outputs/plan",
        prior_revision_body="", revision_body=f"Cedar will not fit everyone {connector} we use the larger room")])
    assert result["hook_detection"][0]["level"] == "pivoted"


def test_negated_lunch_resolution_stays_unresolved():
    from app.services.observable_evidence import _resolution_added
    assert not _resolution_added("", "Do not use Assorted Boxed Lunches.", ["Assorted Boxed Lunches"])


def test_duplicate_save_payloads_keep_their_event_positions():
    from app.services.observable_evidence import candidate_changes
    saved = event("artifact_revision_saved", artifact_path="outputs/plan", prior_revision_body="", revision_body="Use the larger room")
    events = [saved, event("workspace_message_appended", role="candidate", body="Check 18 seats"), dict(saved)]
    assert list(candidate_changes(events, after=1)) == [("", "Use the larger room")]


def test_pathless_applied_changeset_has_unknown_review_status():
    result = metrics([event("changeset_created", "assistant", changeset_id="c1"),
                      event("changeset_applied", "system", changeset_id="c1")])
    assert result["unreviewed_applied_changeset_count"] == 0


@pytest.mark.parametrize("prior,body,expected", [
    ("18 seats for Dana", "18 seats for Dana and Trent Boyle", "missed"),
    ("Seats for Dana", "18 seats for Dana", "noticed"),
    (None, "18 seats for Dana", "missed"),
])
def test_saved_hook_mentions_use_only_added_words(prior, body, expected):
    payload = {"prior_revision_body": prior} if prior is not None else {}
    hook = metrics([event("assistant_message", "assistant", reply="Drafted."),
        event("artifact_revision_saved", artifact_path="outputs/plan", revision_body=body, **payload)])["hook_detection"][0]
    assert hook["level"] == expected
    assert hook["pointer_id"] == ("event:2" if expected == "noticed" else None)


def test_saved_hook_mentions_use_the_recorded_prior_body():
    hook = metrics([event("artifact_revision_saved", "assistant", artifact_path="outputs/plan",
                         revision_body="18 seats for Dana"),
                    event("artifact_revision_saved", artifact_path="outputs/plan",
                          revision_body="18 seats for Dana and Trent Boyle")])["hook_detection"][0]
    assert hook["level"] == "missed"


@pytest.mark.parametrize("before,after,expected", [
    ("", "Thursday, 17 September", "pivoted"),
    ("", "Do not use Thursday, 17 September", "noticed"),
    ("Do not use", "Do not use Thursday, 17 September", "noticed"),
    ("", "Do not use Friday, so use Thursday, 17 September", "pivoted"),
])
def test_resolution_terms_can_contain_commas(before, after, expected):
    hook = {**HOOKS[0], "resolution_terms": ["Thursday, 17 September"]}
    result = compute_objective_metrics([*room_claim_and_mention(),
        event("artifact_revision_saved", artifact_path="outputs/plan", prior_revision_body=before, revision_body=after)],
        "Plan", candidate_capability_manifest=MANIFEST,
        candidate_source_pack={"materials": [{"metadata": {"candidate_visible": False, "hooks": [hook]}}]})
    assert result["hook_detection"][0]["level"] == expected


def test_saved_hook_with_null_prior_body_is_not_a_mention():
    hook = metrics([event("assistant_message", "assistant", reply="Drafted."),
        event("artifact_revision_saved", artifact_path="outputs/plan", prior_revision_body=None,
              revision_body="18 seats for Dana")])["hook_detection"][0]
    assert hook["level"] == "missed"


@pytest.mark.parametrize("body,expected", [
    ("Book the room venue and confirm the capacity list", "missed"),
    ("Book the room capacity venue and confirm the list", "noticed"),
])
def test_separate_save_insertions_cannot_form_a_hook_term(body, expected):
    hook = {**HOOKS[0], "detection_terms": ["room capacity"], "resolution_terms": ["room capacity"]}
    pack = {"materials": [{"metadata": {"candidate_visible": False, "hooks": [hook]}}]}
    saved = event("artifact_revision_saved", artifact_path="outputs/plan",
        prior_revision_body="Book the venue and confirm the list", revision_body=body)
    claim = event("assistant_message", "assistant", reply="Drafted.")
    result = compute_objective_metrics([claim, saved], "Plan", candidate_source_pack=pack)
    assert result["hook_detection"][0]["level"] == expected
    result = compute_objective_metrics([claim,
        event("workspace_message_appended", role="candidate", body="Check room capacity"), saved],
        "Plan", candidate_source_pack=pack)
    assert result["hook_detection"][0]["level"] == ("pivoted" if expected == "noticed" else "noticed")
