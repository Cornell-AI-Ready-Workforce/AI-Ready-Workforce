from __future__ import annotations

from app.services.reviewer_agreement import human_vs_model_agreement


def test_human_vs_model_agreement_uses_exact_d24_integer_denormalization():
    rating_artifacts = [
        {
            "dimension_scores": [
                {"name": "task_framing", "weight": 50, "score": 4},
                {"name": "communication", "weight": 50, "score": 1},
            ]
        }
    ]

    result = human_vs_model_agreement(
        rating_artifacts,
        {"task_framing": 0.8, "communication": 1.2},
    )

    assert result.agreement == 1.0
    assert result.compared_dimensions == 1
    assert result.excluded_dimensions == 1


def test_human_vs_model_agreement_excludes_fractional_in_range_fallback_score():
    rating_artifacts = [
        {
            "dimension_scores": [
                {"name": "task_framing", "weight": 50, "score": 4},
                {"name": "communication", "weight": 50, "score": 4},
            ]
        }
    ]

    result = human_vs_model_agreement(
        rating_artifacts,
        {"task_framing": 0.8, "communication": 0.73},
    )

    assert result.agreement == 1.0
    assert result.compared_dimensions == 1
    assert result.excluded_dimensions == 1
