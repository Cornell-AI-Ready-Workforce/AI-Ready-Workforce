from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
API_ROOT = REPO_ROOT / "apps" / "api"
OPENAPI_PATH = REPO_ROOT / "contracts" / "api" / "openapi.yaml"
EXAMPLES_PATH = API_ROOT / "fixtures" / "api_examples.json"

if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.services.exporting import EXPORT_CSV_HEADERS, EXPORT_SCHEMA_VERSION
from app.services.research_exports import (
    DERIVED_RECORD_CLASSES,
    FEEDBACK_INSTANCE_EXPORT_FIELDS,
    RAW_RECORD_CLASSES,
    RESEARCH_EXPORT_SCHEMA_VERSION,
    _schema_files,
)
from app.services.research_export_provenance import FAMILY_VERSION_EXPORT_FIELDS


def _load_openapi() -> dict:
    if not OPENAPI_PATH.exists():
        raise RuntimeError(f"export-schema: missing OpenAPI spec at {OPENAPI_PATH}")
    payload = yaml.safe_load(OPENAPI_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError("export-schema: OpenAPI payload must be an object")
    return payload


def _load_examples() -> dict:
    if not EXAMPLES_PATH.exists():
        raise RuntimeError(f"export-schema: missing API examples at {EXAMPLES_PATH}")
    payload = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError("export-schema: API examples payload must be an object")
    return payload


def _expect_object(mapping: dict, key: str) -> dict:
    value = mapping.get(key)
    if not isinstance(value, dict):
        raise RuntimeError(f"export-schema: missing object `{key}`")
    return value


def _check_openapi(payload: dict) -> None:
    paths = _expect_object(payload, "paths")
    _expect_object(paths, "/v1/exports")
    export_run = _expect_object(paths, "/v1/exports/{run_id}")
    get_op = _expect_object(export_run, "get")
    responses = _expect_object(get_op, "responses")
    success = _expect_object(responses, "200")
    content = _expect_object(success, "content")
    app_json = _expect_object(content, "application/json")
    schema = _expect_object(app_json, "schema")
    if schema.get("$ref") != "#/components/schemas/ExportBundle":
        raise RuntimeError("export-schema: /v1/exports/{run_id} must reference ExportBundle")

    components = _expect_object(payload, "components")
    schemas = _expect_object(components, "schemas")
    export_bundle = _expect_object(schemas, "ExportBundle")
    properties = _expect_object(export_bundle, "properties")

    if "schema_version" not in properties:
        raise RuntimeError("export-schema: ExportBundle missing `schema_version`")
    if "csv_headers" not in properties:
        raise RuntimeError("export-schema: ExportBundle missing `csv_headers`")


def _check_examples(payload: dict) -> None:
    attempt = _expect_object(payload, "research_session_attempt")
    for field in FAMILY_VERSION_EXPORT_FIELDS:
        if field not in attempt:
            raise RuntimeError(f"export-schema: research session attempt missing `{field}`")
    feedback = _expect_object(payload, "research_feedback_instance")
    for field in FEEDBACK_INSTANCE_EXPORT_FIELDS:
        if field not in feedback:
            raise RuntimeError(f"export-schema: research feedback missing `{field}`")
    if feedback["displayed_at"] is not None:
        raise RuntimeError("export-schema: undisplayed feedback fixture must have null displayed_at")
    job_result = _expect_object(payload, "job_result_export_completed")
    response = _expect_object(job_result, "response")
    result = _expect_object(response, "result")

    schema_version = result.get("schema_version")
    if schema_version != EXPORT_SCHEMA_VERSION:
        raise RuntimeError(
            "export-schema: schema_version mismatch "
            f"(examples={schema_version}, backend={EXPORT_SCHEMA_VERSION})"
        )

    headers = result.get("csv_headers")
    if headers != EXPORT_CSV_HEADERS:
        raise RuntimeError("export-schema: csv_headers mismatch between examples and backend")


def _check_research_schema() -> None:
    if RESEARCH_EXPORT_SCHEMA_VERSION != "1.12":
        raise RuntimeError("export-schema: research version must be 1.12")
    for kind, classes in (("raw", RAW_RECORD_CLASSES), ("derived", DERIVED_RECORD_CLASSES)):
        files = _schema_files(kind, classes)
        if set(files) != {"README.md", "schema/events.json", "schema/records.json"}:
            raise RuntimeError("export-schema: missing research schema files")
        records = json.loads(files["schema/records.json"])
        for name in (("sessions", "submissions") if kind == "raw" else ("participant_context",)):
            if "submit_source" not in records[name]["columns"]:
                raise RuntimeError(f"export-schema: {name} missing submit_source")
        if kind == "raw" and "format" not in records["artifact_revisions"]["columns"]:
            raise RuntimeError("export-schema: artifact_revisions missing format")
        for name, definition in records.items():
            if not set(definition["join_keys"]) <= set(definition["columns"]):
                raise RuntimeError(f"export-schema: {name} has an unknown join key")
            if not all(isinstance(value, str) and value for value in definition["columns"].values()):
                raise RuntimeError(f"export-schema: {name} has an invalid SQL type")
        if kind == "raw":
            for field in ("assistant_turn_id", "request_message_id", "step_index", "tool_invocation_id", "thought_heading"):
                if field not in records["llm_calls"]["columns"]:
                    raise RuntimeError(f"export-schema: llm_calls missing {field}")
        else:
            if not {"score_runs", "calibration_scores", "calibration_adjudications"} <= records.keys():
                raise RuntimeError("export-schema: missing score provenance classes")
            context = records["participant_context"]["columns"]
            if context.get("paused_count") != "INTEGER" or context.get("paused_seconds_total") != "FLOAT":
                raise RuntimeError("export-schema: participant_context missing pause totals or incorrect types")
            columns = records["scores"]["columns"]
            if any("score_status" not in records[name]["columns"]
                   for name in ("scores", "reports", "employer_analysis", "interpretations")):
                raise RuntimeError("export-schema: score rows missing score_status")
            if {"dimension_evidence", "trigger_evidence", "adaptive_level", "move_inventory_version"} & columns.keys():
                raise RuntimeError("export-schema: scores exposes retired scorer fields")
            if not {"served", "run_mode"} <= columns.keys():
                raise RuntimeError("export-schema: scores missing served or run_mode")
            if {"llm_traces", "judgment_annotations"} & columns.keys():
                raise RuntimeError("export-schema: scores exposes excluded fields")
        events = json.loads(files["schema/events.json"])
        if any(not set(event["allowed_producers"]) <= events["producers"].keys() for event in events["events"].values()):
            raise RuntimeError("export-schema: unknown event producer")


def main() -> int:
    _check_openapi(_load_openapi())
    _check_examples(_load_examples())
    _check_research_schema()
    print("export-schema: OK")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"export-schema: FAIL ({exc})", file=sys.stderr)
        raise SystemExit(1)
