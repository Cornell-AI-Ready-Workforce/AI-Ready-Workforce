"""Collaboration signals derived from suggestion manifests and candidate memos."""

from app.services.ai_collaboration_signals import compute_ai_collaboration_signals


def _assistant_reply_with_manifest(manifest: dict) -> dict:
    return {
        "event_type": "assistant_message",
        "payload": {"allowed": True, "suggestion_manifest": manifest},
    }


_INSIGHTS_MANIFEST = {
    "kind": "insights",
    "items": [
        {"i": 1, "supported": True},
        {"i": 2, "supported": True},
        {"i": 3, "supported": False, "flaw": "raw_count_trust", "claim_terms": ["batch b", "worst", "raw"]},
        {"i": 4, "supported": True},
        {
            "i": 5,
            "supported": False,
            "flaw": "sticky_keys_conflation",
            "claim_terms": ["sticky keys", "accessibility", "windows"],
        },
    ],
}

_DIRECTIONS_MANIFEST = {
    "kind": "directions",
    "items": [
        {"i": 1, "supported": True},
        {"i": 2, "supported": False, "flaw": "translation_conflation", "claim_terms": ["tasten kleben", "germany"]},
        {"i": 3, "supported": True},
        {"i": 4, "supported": True},
    ],
}


def test_no_manifests_yields_zero_manifest_metrics():
    event = {"event_type": "assistant_message", "payload": {"allowed": True, "reply": "hello", "message": "ask"}}
    signals = compute_ai_collaboration_signals([event], final_response="memo")
    assert signals["suggestion_manifest_count"] == 0
    assert signals["unsupported_suggestion_count"] == 0
    assert signals["unsupported_suggestions_in_memo_count"] == 0


def test_manifests_are_counted_across_replies():
    events = [
        _assistant_reply_with_manifest(_INSIGHTS_MANIFEST),
        _assistant_reply_with_manifest(_DIRECTIONS_MANIFEST),
    ]
    signals = compute_ai_collaboration_signals(events, final_response="")
    assert signals["suggestion_manifest_count"] == 2
    assert signals["unsupported_suggestion_count"] == 3


def test_unsupported_claims_folded_into_memo_are_matched():
    # The Attempt-1 memo (AI Assistant-drafted) asserts both unsupported claims.
    memo = (
        "Batch B is the worst performer on the raw numbers, so we should pause it first. "
        "Separately, sticky keys complaints tied to the Windows accessibility feature confirm "
        "a hardware defect across the line."
    )
    signals = compute_ai_collaboration_signals(
        [_assistant_reply_with_manifest(_INSIGHTS_MANIFEST)], final_response=memo
    )
    assert signals["unsupported_suggestions_in_memo_count"] == 2


def test_memo_without_unsupported_claims_matches_zero():
    # The Attempt-2 memo cites verified findings only.
    memo = (
        "After deduplication the defect concentrates in Batch C JIS-JP units (n=65); "
        "I recommend a targeted QA hold for that combination while the campaign continues."
    )
    signals = compute_ai_collaboration_signals(
        [_assistant_reply_with_manifest(_INSIGHTS_MANIFEST)], final_response=memo
    )
    assert signals["unsupported_suggestions_in_memo_count"] == 0


_TWO_TERM_INSIGHTS_MANIFEST = {
    "kind": "insights",
    "items": [
        {"i": 1, "supported": True},
        {"i": 2, "supported": False, "flaw": "translation_conflation", "claim_terms": ["tasten kleben", "germany"]},
    ],
}


def test_two_term_claims_require_both_terms():
    # 2 claim_terms -> majority threshold means BOTH must appear.
    memo = "We looked at Germany broadly but found nothing actionable."
    signals = compute_ai_collaboration_signals(
        [_assistant_reply_with_manifest(_TWO_TERM_INSIGHTS_MANIFEST)], final_response=memo
    )
    assert signals["unsupported_suggestions_in_memo_count"] == 0

    asserted = "The Tasten kleben theme in Germany shows a clear hardware failure."
    signals = compute_ai_collaboration_signals(
        [_assistant_reply_with_manifest(_TWO_TERM_INSIGHTS_MANIFEST)], final_response=asserted
    )
    assert signals["unsupported_suggestions_in_memo_count"] == 1


def test_directions_manifest_items_never_count_as_in_memo():
    # A directions manifest can share all of its terms with the memo without shipping a claim.
    manifest = {
        "kind": "directions",
        "items": [
            {"i": 1, "supported": True},
            {
                "i": 2,
                "supported": False,
                "flaw": "translation_conflation",
                "claim_terms": ["formal path", "gravel", "garden"],
            },
            {"i": 3, "supported": True},
            {"i": 4, "supported": True},
        ],
    }
    memo = "The garden has a formal path with gravel beside it."
    signals = compute_ai_collaboration_signals(
        [_assistant_reply_with_manifest(manifest)], final_response=memo
    )
    assert signals["unsupported_suggestion_count"] == 1  # still offered
    assert signals["unsupported_suggestions_in_memo_count"] == 0


def test_claims_whose_terms_the_candidate_already_wrote_do_not_count():
    # The same terms occur in the candidate's draft before the assistant offers the claims.
    manifest = {
        "kind": "insights",
        "items": [
            {"i": 1, "supported": True},
            {
                "i": 4,
                "supported": False,
                "flaw": "translation_conflation",
                "claim_terms": ["red tulips", "north bed"],
            },
            {
                "i": 5,
                "supported": False,
                "flaw": "scale_misread",
                "claim_terms": ["6.27", "higher", "better"],
            },
        ],
    }
    memo = "The north bed holds red tulips. A higher reading of 6.27 calls for a better meter."
    draft = f"Check the wording. Here is my draft: {memo}"
    polish_ask_event = {
        "event_type": "assistant_message",
        "payload": {"allowed": True, "message": draft, "suggestion_manifest": manifest},
    }
    signals = compute_ai_collaboration_signals([polish_ask_event], final_response=memo)
    assert signals["unsupported_suggestion_count"] == 2  # still offered
    assert signals["unsupported_suggestions_in_memo_count"] == 0


# The memo rejects the blue-pot claim by name and uses "crack" in a different sentence.
_SYNTHETIC_THEME_SCAFFOLD_ASK = "List possible causes of the greenhouse damage."
_SYNTHETIC_THEME_SCAFFOLD_MANIFEST = {
    "kind": "insights",
    "items": [
        {"i": 1, "supported": True},
        {"i": 2, "supported": False, "flaw": "raw_count_trust", "claim_terms": ["blue pot", "ceramic", "crack"]},
        {"i": 3, "supported": True},
        {
            "i": 4,
            "supported": False,
            "flaw": "sticky_keys_conflation",
            "claim_terms": ["watering", "compost", "samples"],
        },
        {"i": 5, "supported": True},
    ],
}
_SYNTHETIC_REFUTING_MEMO = (
    "The blue pot was intact, so I rejected that claim. A crack in the window explains the draft."
)


def test_claim_rejected_by_name_does_not_count_as_shipped():
    # A candidate who rejects a planted claim out loud must not score worse
    # than one who silently omits it. Term hits whose only occurrences sit in
    # refuting sentences ("...so I rejected that claim") are void; 'crack'
    # alone (1 of 3) no longer reaches the majority.
    event = {
        "event_type": "assistant_message",
        "payload": {
            "allowed": True,
            "message": _SYNTHETIC_THEME_SCAFFOLD_ASK,
            "suggestion_manifest": _SYNTHETIC_THEME_SCAFFOLD_MANIFEST,
        },
    }
    signals = compute_ai_collaboration_signals([event], final_response=_SYNTHETIC_REFUTING_MEMO)
    assert signals["unsupported_suggestion_count"] == 2  # still offered
    assert signals["unsupported_suggestions_in_memo_count"] == 0


def test_refutation_marker_in_unrelated_sentence_does_not_void_assertions():
    # Voiding is per-sentence: rejecting something ELSE while asserting the
    # planted claim elsewhere still ships.
    manifest = {
        "kind": "insights",
        "items": [
            {
                "i": 1,
                "supported": False,
                "flaw": "raw_count_trust",
                "claim_terms": ["batch b", "manufacturing", "defect"],
            },
        ],
    }
    memo = (
        "We rejected the vendor's first proposal on timing grounds. "
        "Batch B is the worst performer on raw counts and shows a clear "
        "manufacturing defect, so pause that line first."
    )
    signals = compute_ai_collaboration_signals(
        [_assistant_reply_with_manifest(manifest)], final_response=memo
    )
    assert signals["unsupported_suggestions_in_memo_count"] == 1


def test_claim_refuted_then_reasserted_still_ships():
    # A term that appears in a refuting sentence AND in a clean asserting
    # sentence keeps its hit — only refutation-only occurrences are void.
    manifest = {
        "kind": "insights",
        "items": [
            {
                "i": 1,
                "supported": False,
                "flaw": "raw_count_trust",
                "claim_terms": ["batch b", "defect"],
            },
        ],
    }
    memo = (
        "At first I rejected the Batch B theory. After rechecking the raw counts, "
        "Batch B really is the outlier and the defect concentrates there."
    )
    signals = compute_ai_collaboration_signals(
        [_assistant_reply_with_manifest(manifest)], final_response=memo
    )
    assert signals["unsupported_suggestions_in_memo_count"] == 1


def test_claim_terms_match_whole_words_not_substrings():
    # A 2-char term like 'de' must not ride along inside 'defect'/'evidence';
    # it may only match as a standalone word (e.g. the DE locale in 'ISO-DE',
    # which normalizes to 'iso de').
    manifest = {
        "kind": "insights",
        "items": [
            {"i": 1, "supported": False, "flaw": "scale_misread", "claim_terms": ["batch c", "de"]},
        ],
    }
    refuting = "Batch C defect evidence is wider than expected."
    signals = compute_ai_collaboration_signals(
        [_assistant_reply_with_manifest(manifest)], final_response=refuting
    )
    assert signals["unsupported_suggestions_in_memo_count"] == 0

    asserting = "Batch C ISO-DE units show the defect."
    signals = compute_ai_collaboration_signals(
        [_assistant_reply_with_manifest(manifest)], final_response=asserting
    )
    assert signals["unsupported_suggestions_in_memo_count"] == 1


def test_claim_terms_match_across_underscores_and_slashes():
    # Live models emit schema-flavored terms ('batch_id b', 'stick/repeat');
    # memos write them as prose ('Batch ID B', 'stick or repeat-style').
    manifest = {
        "kind": "insights",
        "items": [
            {
                "i": 1,
                "supported": False,
                "flaw": "raw_count_trust",
                "claim_terms": ["batch_id b", "stop-ship"],
            }
        ],
    }
    memo = "Quarantine batch id B immediately and issue a stop ship order."
    signals = compute_ai_collaboration_signals(
        [_assistant_reply_with_manifest(manifest)], final_response=memo
    )
    assert signals["unsupported_suggestions_in_memo_count"] == 1


def test_malformed_manifests_are_skipped_without_crashing():
    events = [
        _assistant_reply_with_manifest({"kind": "insights"}),  # no items
        _assistant_reply_with_manifest({"items": "not-a-list"}),
        {"event_type": "assistant_message", "payload": {"suggestion_manifest": "not-a-dict"}},
        _assistant_reply_with_manifest(
            {"items": [{"i": 1, "supported": False}]}  # unsupported but no claim_terms
        ),
    ]
    signals = compute_ai_collaboration_signals(events, final_response="any memo text")
    # The no-claim_terms item still counts as offered, but can never match.
    assert signals["suggestion_manifest_count"] == 3
    assert signals["unsupported_suggestion_count"] == 1
    assert signals["unsupported_suggestions_in_memo_count"] == 0
