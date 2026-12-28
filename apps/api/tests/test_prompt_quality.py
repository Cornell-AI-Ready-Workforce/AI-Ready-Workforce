"""The candidate text guard for internal metric keys."""


def test_guard_flags_a_metric_key_in_the_candidate_narrative():
    from app.services.scoring import candidate_facing_metric_key_leaks

    findings = candidate_facing_metric_key_leaks(
        summary="You accepted every change set (ai_accept_ratio: 1.0).",
        suggestions=[],
    )
    assert findings == ["metric_key_in_narrative_summary:ai_accept_ratio"]


def test_guard_flags_a_metric_key_in_a_suggestion():
    from app.services.scoring import candidate_facing_metric_key_leaks

    findings = candidate_facing_metric_key_leaks(
        summary="Clean narrative.",
        suggestions=["Raise your post_ai_validation_count next time."],
    )
    assert findings == ["metric_key_in_suggestion:post_ai_validation_count"]


def test_guard_passes_clean_candidate_text_including_file_names():
    from app.services.scoring import candidate_facing_metric_key_leaks

    assert (
        candidate_facing_metric_key_leaks(
            summary=(
                "You opened solicitation_excerpt.md and pro_intake_form.csv, then applied "
                "every assistant change set without running a check of your own."
            ),
            suggestions=["Cross-check the routing guide against bowers_contacts.csv."],
        )
        == []
    )
