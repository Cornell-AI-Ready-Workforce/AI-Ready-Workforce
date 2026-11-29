from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from app.services.agent_bundle_ab_report import (
    build_agent_bundle_ab_reveal_payload,
    render_agent_bundle_ab_report,
)


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"json_object_required:{path.name}")
    return value


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        value = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError(f"jsonl_object_required:{path.name}:{line_number}")
        rows.append(value)
    return rows


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
    )


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _progress_callback() -> Any:
    ordinal = 0

    def emit(event: dict[str, Any]) -> None:
        nonlocal ordinal
        ordinal += 1
        suffix = f" error={event['error']}" if event.get("error") else ""
        print(
            f"call={ordinal} arm={event['arm_id']} latency_ms={event['latency_ms']} "
            f"status={event['status']}{suffix}",
            flush=True,
        )

    return emit


def _write_report_artifacts(
    output: Path,
    *,
    manifest: dict[str, Any],
    report_cases: list[dict[str, Any]],
    blind_mapping: dict[str, dict[str, str]],
) -> None:
    (output / "blind_review.html").write_text(
        render_agent_bundle_ab_report(
            manifest=manifest,
            case_results=report_cases,
            blind_mapping=blind_mapping,
        ),
        encoding="utf-8",
    )
    (output / "reveal.json").write_text(
        json.dumps(
            build_agent_bundle_ab_reveal_payload(
                manifest=manifest,
                case_results=report_cases,
                blind_mapping=blind_mapping,
            ),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
