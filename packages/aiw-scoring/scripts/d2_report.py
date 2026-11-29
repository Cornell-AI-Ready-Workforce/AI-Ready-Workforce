"""Private D2 comparison tables and reply diagnostics."""

import base64
import csv
import json
import os
import re
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from d2_arms import ARMS, PASSES, comparison_for
from d2_delegation_report import delegation_tables
from d2_evidence import private_dir, read_json, write_json
from d2_local import load_manifest

from aiw_scoring import rubric_schemas
from aiw_scoring.engine_api import compile_unit


def call_receipts(out: Path) -> list[dict]:
    result = []
    for path in sorted(out.glob("calls/*/*/*/reply.json")):
        row = read_json(path)
        # Replayed copies refer to the original paid reply retained in a stopped folder.
        if "replayed_from" in row:
            continue
        if not {"reply", "error"}.intersection(row):
            continue
        row["session_id"] = path.parts[-4]
        folder = re.split(r"\.(?:stopped|failed)-", path.parts[-3], maxsplit=1)
        row["pass"] = folder[0]
        row["stopped"] = int(folder[1]) if ".stopped-" in path.parts[-3] else 0
        if ".failed-" in path.parts[-3]:
            row["failed_try"] = int(folder[1])
        row["attempt"] = int(path.parts[-2])
        result.append(row)
    return result


def scan_reply(row: dict, removed_fields: set[str], comparison: str = "description") -> dict:
    raw = base64.b64decode(row.get("reply", {}).get("body", ""))
    content = raw.decode("utf-8", errors="replace")
    reasoning = ""
    try:
        message = json.loads(raw)["choices"][0]["message"]
        content = message.get("content")
        if not isinstance(content, str):
            content = json.dumps(content)
        reasoning_parts = []
        for key in ("reasoning_content", "reasoning", "reasoning_details"):
            value = message.get(key)
            if value is not None:
                reasoning_parts.append(value if isinstance(value, str) else json.dumps(value))
        reasoning = "\n".join(reasoning_parts)
    except ValueError, KeyError, IndexError, TypeError, AttributeError:
        pass

    fields = "|".join(re.escape(field) for field in sorted(removed_fields))
    explicit = re.compile(
        r"\b(?:des_(?:3|11)|description\s+(?:items?\s+)?(?:3|11)"
        r"(?:\s*(?:,|and|or|/)\s*(?:3|11))*|" + fields + r")\b",
        re.I,
    )
    config = comparison_for(comparison)
    numbers = r"(?<![\w])(?:3|11)(?![\w])"
    if comparison == "delegation":
        explicit = re.compile(
            r"\b(?:del_5|(?:delegation\s+)?items?\s+5|" + fields + r")\b", re.I,
        )
        numbers = r"(?<![\w])5(?![\w])"
    result = {
        "session_id": row["session_id"], "pass": row["pass"],
        "attempt": row["attempt"], "stopped": row.get("stopped", 0),
    }
    if comparison == "delegation":
        result["failed_try"] = row.get("failed_try", 0)
    for kind, text in (("content", content), ("reasoning", reasoning)):
        try:
            answer = json.loads(text)
        except ValueError, TypeError:
            answer = {}
        cannot = answer.get("cannot_assess_items", []) if isinstance(answer, dict) else []
        if not isinstance(cannot, list):
            cannot = []
        result[f"{kind}_removed_fields"] = len(re.findall(r'"(?:' + fields + r')"\s*:', text))
        result[f"{kind}_removed_cannot_assess"] = sum(
            isinstance(item, dict) and item.get("item") in config.removed for item in cannot
        )
        result[f"{kind}_explicit_references"] = len(list(explicit.finditer(text)))
        result[f"{kind}_ambiguous_numbers"] = len(
            re.findall(numbers, explicit.sub("", text))
        )
    return result


def write_table(out: Path, name: str, rows: list[dict]) -> None:
    private_dir(out)
    fd, temporary = tempfile.mkstemp(dir=out, prefix=f".{name}-")
    try:
        with os.fdopen(fd, "w") as file:
            if rows:
                writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, out / name)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def metric(cell: dict, kind: str, item: str, sources: dict) -> Any:
    if kind == "item_status":
        return cell["item_statuses"][item]
    if kind == "item_answer":
        return cell["raw_answer"][sources[item]]
    if kind == "item_answer_set":
        return {json.dumps(value, sort_keys=True) if isinstance(value, dict) else value
                for value in cell["raw_answer"][sources[item]]}
    if kind == "gate_status":
        return cell["gates"][item]["status"]
    if kind == "gate_record":
        return cell["gates"][item]
    return cell[kind]


def report(out: Path) -> dict:
    """Compare accepted cells and scan all saved replies, including stopped calls."""
    manifest = load_manifest(out)
    comparison = manifest.get("comparison", "description")
    config = comparison_for(comparison)
    sessions = manifest["sessions"]
    outcomes = {}
    for sid in sessions:
        for name in PASSES:
            path = out / "results" / sid / f"{name}.json"
            if path.exists():
                outcomes[sid, name] = read_json(path)

    metrics = {
        "level": [config.dimension],
        "lower_bound": [config.dimension],
        "item_status": manifest["items"],
        "item_answer": manifest["items"],
        "item_answer_set": manifest["items"],
        "gate_status": manifest["gates"],
        "gate_record": manifest["gates"],
    }
    comparisons: list[dict[str, Any]] = []
    for left, right in (("A", "B"), ("A", "library-cut"), ("B", "library-cut")):
        paired = []
        for sid in sessions:
            a = outcomes.get((sid, left), {}).get("cell")
            b = outcomes.get((sid, right), {}).get("cell")
            if a is not None and b is not None:
                paired.append((sid, a, b))
        for kind, names in metrics.items():
            for item in names:
                moved = []
                up = 0
                down = 0
                for sid, a, b in paired:
                    before = metric(a, kind, item, manifest["items"])
                    after = metric(b, kind, item, manifest["items"])
                    if before != after:
                        moved.append(sid)
                    if kind == "level":
                        up += int(after > before)
                        down += int(after < before)
                comparisons.append(dict(
                    pair=f"{left}:{right}", kind=kind, item=item,
                    compared=len(paired), agree=len(paired) - len(moved),
                    moved=len(moved), missing=len(sessions) - len(paired),
                    up=up, down=down, session_ids=";".join(moved),
                ))

    receipts = call_receipts(out)
    removed_fields: set[str] = set(manifest["removed_fields"])
    if comparison == "delegation":
        removed_fields = set()
        resolved = {arm: compile_unit(**manifest["units"][arm]) for arm in ARMS}
        for session in sessions.values():
            schemas = {arm: rubric_schemas.generate_schemas(
                unit.rubric, session["inputs"]["arms"][arm]["facts"]
            )[config.dimension] for arm, unit in resolved.items()}
            removed_fields.update(set(schemas["score-cut"]["properties"]) - set(
                schemas["library-cut"]["properties"]
            ))
    scans = [scan_reply(row, removed_fields, comparison) for row in receipts]
    retries = dict.fromkeys(PASSES, 0)
    for row in receipts:
        headers = row.get("reply", {}).get("headers", {})
        for name, value in headers.items():
            if name.lower() == "x-litellm-attempted-retries":
                retries[row["pass"]] += int(value)
    failures = Counter(row["failure"] for row in outcomes.values() if row["cell"] is None)
    summary = dict(
        planned_sessions=len(sessions),
        refused_sessions=len(manifest["refused"]),
        items_compared=len(manifest["items"]),
        gates_compared=len(manifest["gates"]),
        items_excluded=sorted(config.removed),
        reply_count=sum("reply" in row for row in receipts),
        pending_passes=len(PASSES) * len(sessions) - len(outcomes),
        failed_passes=sum(row["cell"] is None for row in outcomes.values()),
        failure_codes=dict(failures),
        proxy_retries_per_pass=retries,
        proxy_retries_total=sum(retries.values()),
    )
    if comparison == "delegation":
        lists, extra = delegation_tables(out, manifest, outcomes, comparisons)
        summary.update(extra)
        write_table(out, "delegation-lists.csv", lists)
    result = dict(summary=summary, comparisons=comparisons, scan=scans)
    if comparison == "delegation":
        result["delegation_lists"] = lists
    write_table(out, "comparison.csv", comparisons)
    write_table(out, "reply-scan.csv", scans)
    write_json(out / "comparison.json", result)
    return result
