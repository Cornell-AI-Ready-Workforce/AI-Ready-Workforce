from __future__ import annotations

import base64
import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import inspect as sqlalchemy_inspect

from app.schemas.score_protocols import StepsSessionRecord


def json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        resolved = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return resolved.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return {"encoding": "base64", "data": base64.b64encode(value).decode("ascii")}
    if isinstance(value, dict):
        return {str(key): json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def normalized_key(value: object) -> str:
    with_word_boundaries = re.sub(
        r"(?<=[a-z0-9])(?=[A-Z])",
        "_",
        str(value).strip(),
    )
    return re.sub(r"[^a-z0-9]+", "_", with_word_boundaries.lower()).strip("_")


def _confidence_key(key: object) -> bool:
    # Model confidence and the scorer's certainty never leave a research export. Certainty matches
    # only as a whole word, because "uncertainty_handling" is a rubric dimension.
    normalized = normalized_key(key)
    return "confidence" in normalized.replace("_", "") or "certainty" in normalized.split("_")


def without_confidence_fields(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): without_confidence_fields(item) for key, item in value.items() if not _confidence_key(key)}
    if isinstance(value, list):
        return [without_confidence_fields(item) for item in value]
    return value


def steps_record_exportable(record: Any) -> bool:
    """A steps_v1 session_record leaves only as a StepsSessionRecord: levels, counts, statuses, order
    and pins, with no answer text."""
    try:
        StepsSessionRecord.model_validate(record)
    except ValidationError:
        return False
    return True


def served_runs(score_runs: list[dict[str, Any]]) -> dict[Any, dict[str, Any]]:
    """The served flag and run mode for the score rows of each run. A served row is the one reports read: its run is
    current and completed."""
    return {
        run["id"]: {"served": run["is_current"] is True and run["status"] == "completed", "run_mode": run["mode"]}
        for run in score_runs
    }


def served_score_rows(
    rows: list[dict[str, Any]], manifest: dict[str, Any], error: type[Exception]
) -> list[dict[str, Any]]:
    """The score rows a reader may use. From export schema 1.8 a session can also hold version rows, so only served
    rows count. A served flag that is not a bool, or a second served row for one session, raises error. Older exports
    keep every row."""
    if tuple(map(int, str(manifest["export_schema_version"]).split("."))) < (1, 8):
        return rows
    if any(not isinstance(row.get("served"), bool) for row in rows):
        raise error("served_flag_invalid")
    served = [row for row in rows if row.get("served") is True]
    if len({str(row.get("session_id")) for row in served}) != len(served):
        raise error("served_score_ambiguous")
    return served


def served_scores_by_session(
    records: dict[str, list[dict[str, Any]]], manifest: dict[str, Any], error: type[Exception]
) -> dict[str, dict[str, Any]]:
    """One score row per session. Before schema 1.8 the last row wins, as the A/B harness always read it."""
    return {str(row.get("session_id")): row for row in served_score_rows(records.get("scores", []), manifest, error)}


def model_columns(model: Any) -> dict[str, str]:
    return {column.name: str(column.type) for column in sqlalchemy_inspect(model).columns
            if column.info.get("export", True)}


def column_names(model: Any, *, excluded_columns: frozenset[str]) -> list[str]:
    return [name for name in model_columns(model) if name not in excluded_columns]


def serialized_row(
    row: Any,
    *,
    excluded_columns: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    mapper = sqlalchemy_inspect(type(row))
    for attribute in mapper.column_attrs:
        column_name = attribute.columns[0].name
        if column_name in excluded_columns or not attribute.columns[0].info.get("export", True):
            continue
        payload[column_name] = json_value(getattr(row, attribute.key))
    return payload


def serialized_mapping(model: Any, row: dict[str, Any], *, excluded_columns: frozenset[str] = frozenset()) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    mapper: Any = sqlalchemy_inspect(model)
    for attribute in mapper.column_attrs:
        column_name = attribute.columns[0].name
        if column_name in excluded_columns or not attribute.columns[0].info.get("export", True):
            continue
        source_name = attribute.key if attribute.key in row else column_name
        payload[column_name] = json_value(row[source_name])
    return payload


def records_jsonl(rows: list[dict[str, Any]]) -> bytes:
    return "".join(
        json.dumps(
            # Sort only record fields; nested JSON order is part of the stored evidence.
            dict(sorted(json_value(row).items())),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n"
        for row in rows
    ).encode("utf-8")


def jsonl(
    rows: list[Any],
    *,
    excluded_columns: frozenset[str] = frozenset(),
) -> bytes:
    return records_jsonl([serialized_row(row, excluded_columns=excluded_columns) for row in rows])


def mapping_jsonl(model: Any, rows: list[dict[str, Any]], *, excluded_columns: frozenset[str] = frozenset()) -> bytes:
    return records_jsonl([serialized_mapping(model, row, excluded_columns=excluded_columns) for row in rows])


def validate_relative_archive_path(path: str) -> None:
    candidate = Path(path)
    if not candidate.parts or candidate.is_absolute() or ".." in candidate.parts or "\\" in path:
        raise RuntimeError("candidate export produced an unsafe archive path")
