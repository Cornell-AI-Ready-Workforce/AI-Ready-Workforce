from types import SimpleNamespace

from app.services.segment_export import segment_count_rows


def test_segment_count_rows_keep_each_sessions_own_functions_and_versions():
    segments = [
        SimpleNamespace(session_id="a", function="Evaluate", classifier_version="v2"),
        SimpleNamespace(session_id="b", function="Decide", classifier_version="v3"),
        SimpleNamespace(session_id="a", function="Correct", classifier_version="v1"),
        SimpleNamespace(session_id="a", function="Evaluate", classifier_version="v2"),
    ]
    first, second, third = segment_count_rows(["a", "b", "c"], segments, {"b": {"status": "ok"}})

    assert (first["classifier_versions"], first["evaluate_correct_count"], first["annotation_result"]) == (["v1", "v2"], 3, None)
    assert first["function_counts"]["Evaluate"] == 2
    assert (second["classifier_versions"], second["annotation_result"]) == (["v3"], {"status": "ok"})
    assert (third["classifier_versions"], sum(third["function_counts"].values())) == ([], 0)
