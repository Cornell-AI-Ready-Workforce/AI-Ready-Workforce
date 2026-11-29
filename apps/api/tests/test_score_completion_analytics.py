"""GET /v1/analytics/score-completions averages steps_v1 completions only (L541).

A completion row names no protocol. The steps_v1 key is an engine-sha scorer_version and a steps version label (L537);
the endpoint counts every other row, a retired score, in retired_score_excluded_count. Synthetic data only.
"""

from datetime import datetime, timedelta, timezone

from app.db import analytics_outbox as outbox
from app.services.steps_binding import RECOVERY_DAY_LABEL as VERSION_LABEL

ENGINE_SHA = "3e601a4d0"
# A scoring unit's <scenario>_v<N> label (L537).
UNIT_LABEL = "generator_smoke_v1"
# The legacy and moves scorer keys, and two rows that carry only one half of the steps_v1 key.
RETIRED_KEYS = (("0.36.0", "0.1.0"), ("1.11.0", "0.1.0"), ("0.36.0", VERSION_LABEL), (ENGINE_SHA, "0.1.0"))


def _emit(rubric_record_id, scorer_version=ENGINE_SHA, rubric_version=VERSION_LABEL, *, score=0.7, review=False,
          tenant_id="tenant_a"):
    outbox.emit_score_completion(
        tenant_id=tenant_id, candidate_id="c1", scorer_version=scorer_version, rubric_record_id=rubric_record_id,
        rubric_version=rubric_version, rubric_owner_kind="global", overall_score=score, needs_human_review=review)


def test_score_completions_average_steps_rows_only(client, operator_headers) -> None:
    for _ in range(3):
        _emit("rubric-written")
    for score, review in ((0.6, True), (0.8, False)):
        _emit("rubric-oral", score=score, review=review, tenant_id="tenant_b")
    for scorer_version, rubric_version in RETIRED_KEYS:
        _emit("rubric-written", scorer_version, rubric_version, score=0.1, review=True)

    response = client.get("/v1/analytics/score-completions", headers=operator_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert {(item["rubric_record_id"], item["rubric_version"]): (
        item["count"], round(item["avg_score"], 6), item["review_count"]) for item in body["items"]} == {
        ("rubric-written", VERSION_LABEL): (3, 0.7, 0), ("rubric-oral", VERSION_LABEL): (2, 0.7, 1)}
    assert body["retired_score_excluded_count"] == len(RETIRED_KEYS)


def test_score_completions_count_a_unit_label_as_steps(client, operator_headers) -> None:
    _emit("rubric-unit", rubric_version=UNIT_LABEL, score=0.5)
    _emit("rubric-unit", rubric_version=UNIT_LABEL, score=0.9, review=True)
    # A unit label with a moves scorer_version is still retired.
    _emit("rubric-unit", "1.1.0", UNIT_LABEL, score=0.1)

    response = client.get("/v1/analytics/score-completions", headers=operator_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert [(item["rubric_version"], item["count"], round(item["avg_score"], 6), item["review_count"])
            for item in body["items"]] == [(UNIT_LABEL, 2, 0.7, 1)]
    assert body["retired_score_excluded_count"] == 1


def test_score_completions_window_bounds_the_excluded_count(client, operator_headers) -> None:
    _emit("rubric-written")
    _emit("rubric-written", "0.36.0", "0.1.0")
    far_future = (datetime.now(timezone.utc) + timedelta(days=365)).isoformat()

    response = client.get("/v1/analytics/score-completions", params={"since": far_future}, headers=operator_headers)

    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "retired_score_excluded_count": 0}
