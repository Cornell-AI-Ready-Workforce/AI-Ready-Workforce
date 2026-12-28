"""The derived export's segment counts for each session."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, get_args

from app.schemas.segment_annotations import SegmentFunction


def segment_count_rows(session_ids: Iterable[str], segments: list[Any], annotation_results: dict[str, Any]) -> list[dict[str, Any]]:
    counts = {session_id: dict.fromkeys(get_args(SegmentFunction), 0) for session_id in session_ids}
    versions: dict[str, set[str]] = defaultdict(set)
    for segment in segments:
        counts[segment.session_id][segment.function] += 1
        versions[segment.session_id].add(segment.classifier_version)
    return [
        {"session_id": session_id, "function_counts": functions,
         "annotation_result": annotation_results.get(session_id),
         "classifier_versions": sorted(versions[session_id]),
         "evaluate_correct_count": functions["Evaluate"] + functions["Correct"]}
        for session_id, functions in counts.items()
    ]
