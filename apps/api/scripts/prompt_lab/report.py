"""Render a prompt-lab run folder as one self-contained review page, and import owner judgments."""

from __future__ import annotations

import difflib
from html import escape
import json
from pathlib import Path
import re
from typing import Any

import yaml

from .storage import write_json, write_text


AGENTS = ("assistant",)
AGENT_TITLES = {"assistant": "Assistant"}
ARMS = ("production", "proposed")
ARM_TITLES = {"production": "Production", "proposed": "Proposed"}
STATUSES = ("ok", "failed", "unavailable", "harness_error")
ORIGINS = ("real", "hand_written")
LABELS = ("good", "bad", "unreviewed")
PAGE_LABELS = ("good", "bad")
OPS = ("eq", "in", "contains", "not_contains", "exists")
VERDICTS = ("better", "same", "worse", "unsure")
MODES = ("live", "dry_run")
PARITIES = ("equal", "reordered", "differs", "not_recorded", None)
SETTINGS = ("reasoning_effort", "request_timeout_seconds", "max_retries", "max_output_tokens")
# Production sends a duplicate request and cancels the slower one; that call is normal, not a failure.
HEDGE_LOSER = "provider_hedge_winner_chosen"
ID_KEYS = ("condition_id", "move_id", "id")
OUTCOME_KEYS = ("status", "level", "verdict", "band", "outcome")
LONG_TEXT = 200
LONG_BLOCK = 600
_ABSENT = object()
_RESULT_NAME = re.compile(r"(production|proposed)-([1-9][0-9]*)\.json")
_TOKEN = re.compile(r"\s+|\S+")
_PLAIN_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")


def render(run_dir: Path) -> Path:
    run_dir = Path(run_dir)
    manifest = _load_manifest(run_dir)
    cases = _load_cases(run_dir)
    runs = _load_results(run_dir, manifest, cases)
    judgments = {}
    if (run_dir / "judgments.json").exists():
        judgments = _validate_judgments(
            _read_json(run_dir / "judgments.json", "judgments.json"),
            "judgments.json",
            manifest["run_id"],
            {case["id"] for case in cases},
        )["judgments"]
    path = run_dir / "review.html"
    write_text(path, _page(manifest, cases, runs, judgments))
    return path


def import_judgments(run_dir: Path, path: Path) -> Path:
    run_dir, path = Path(run_dir), Path(path)
    manifest = _load_manifest(run_dir)
    case_ids = {case["id"] for case in _load_cases(run_dir)}
    value = _validate_judgments(_read_json(path, path.name), path.name, manifest["run_id"], case_ids)
    target = run_dir / "judgments.json"
    write_json(target, value)
    return target


# Loading. Every check names the file; nothing is filled with a default.


def _require(condition: bool, name: str, problem: str) -> None:
    if not condition:
        raise ValueError(f"{name}: {problem}")


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value)


def _number(value: Any) -> bool:
    return type(value) in (int, float)


def _read_json(path: Path, name: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"{name}: missing") from None
    except json.JSONDecodeError as exc:
        raise ValueError(f"{name}: not valid JSON at line {exc.lineno} column {exc.colno}") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{name}: not readable ({type(exc).__name__})") from None


def _load_manifest(run_dir: Path) -> dict:
    name = "manifest.json"
    manifest = _read_json(run_dir / name, name)
    _require(isinstance(manifest, dict), name, "expected an object")
    _require(_text(manifest.get("run_id")), name, "run_id must be a non-empty string")
    _require(_text(manifest.get("finished_at")), name, "finished_at must be a string; the page renders a finished run")
    _require(
        type(manifest.get("repeats")) is int and manifest["repeats"] >= 1, name, "repeats must be a positive integer"
    )
    arms = manifest.get("arms")
    _require(isinstance(arms, dict) and set(arms) == set(ARMS), name, "arms must hold production and proposed")
    for arm in ARMS:
        _require(
            isinstance(arms[arm], dict) and _text(arms[arm].get("ref")) and _text(arms[arm].get("sha")),
            name,
            f"arms.{arm} needs ref and sha strings",
        )
    return manifest


def _load_cases(run_dir: Path) -> list[dict]:
    name = "cases.yaml"
    try:
        cases = yaml.safe_load((run_dir / name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"{name}: missing") from None
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        raise ValueError(f"{name}: not valid YAML" + (f" at line {mark.line + 1}" if mark else "")) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{name}: not readable ({type(exc).__name__})") from None
    _require(isinstance(cases, list) and bool(cases), name, "expected a non-empty list of cases")
    seen = set()
    for index, case in enumerate(cases, 1):
        _require(isinstance(case, dict) and _text(case.get("id")), name, f"case {index} needs a string id")
        where = f"case {case['id']}"
        _require(case["id"] not in seen, name, f"{where} is duplicated")
        seen.add(case["id"])
        _require(case.get("agent") in AGENTS, name, f"{where} agent must be one of {', '.join(AGENTS)}")
        _require(case.get("origin") in ORIGINS, name, f"{where} origin must be real or hand_written")
        expect = case.get("expect")
        _require(isinstance(expect, dict), name, f"{where} expect must be a mapping")
        _require(expect.get("judgment") in LABELS, name, f"{where} expect.judgment must be good, bad or unreviewed")
        assertions = expect.get("assertions")
        _require(
            isinstance(assertions, list)
            and all(
                isinstance(item, dict) and _text(item.get("path")) and item.get("op") in OPS for item in assertions
            ),
            name,
            f"{where} expect.assertions must be a list of path/op/value checks",
        )
        checklist = expect.get("checklist")
        _require(
            isinstance(checklist, list) and all(isinstance(item, str) for item in checklist),
            name,
            f"{where} expect.checklist must be a list of strings",
        )
        _require(case.get("notes") is None or isinstance(case["notes"], str), name, f"{where} notes must be a string")
    return cases


def _load_results(run_dir: Path, manifest: dict, cases: list[dict]) -> dict[str, dict[str, list[dict]]]:
    repeats = manifest["repeats"]
    results = run_dir / "results"
    _require(results.is_dir(), "results", "missing")
    case_ids = {case["id"] for case in cases}
    for folder in sorted(results.iterdir()):
        if folder.name.startswith("."):
            continue
        _require(folder.is_dir() and folder.name in case_ids, f"results/{folder.name}", "no such case in cases.yaml")
        for item in sorted(folder.iterdir()):
            if item.name.startswith("."):
                continue
            match = _RESULT_NAME.fullmatch(item.name)
            _require(
                bool(match) and int(match[2]) <= repeats and item.is_file(),
                f"results/{folder.name}/{item.name}",
                f"unexpected file (expected production-N.json or proposed-N.json, N 1..{repeats})",
            )
    return {
        case["id"]: {
            arm: [_load_record(run_dir, manifest, case, arm, repeat) for repeat in range(1, repeats + 1)]
            for arm in ARMS
        }
        for case in cases
    }


def _load_record(run_dir: Path, manifest: dict, case: dict, arm: str, repeat: int) -> dict:
    name = f"results/{case['id']}/{arm}-{repeat}.json"
    record = _read_json(run_dir / name, name)
    _require(isinstance(record, dict), name, "expected an object")
    expected = {"case_id": case["id"], "agent": case["agent"], "origin": case["origin"], "arm": arm, "repeat": repeat}
    for key, value in expected.items():
        _require(type(record.get(key)) is type(value) and record[key] == value, name, f"{key} must be {value!r}")
    _require(
        record.get("arm_sha") == manifest["arms"][arm]["sha"],
        name,
        f"arm_sha differs from manifest.json arms.{arm}.sha",
    )
    _require(_text(record.get("harness_sha")), name, "harness_sha must be a non-empty string")
    _require(isinstance(record.get("pack_sha256"), dict), name, "pack_sha256 must be an object")
    _require(record.get("status") in STATUSES, name, f"status must be one of {', '.join(STATUSES)}")
    _require(
        "failure_code" in record and (record["failure_code"] is None or _text(record["failure_code"])),
        name,
        "failure_code must be null or a string",
    )
    # Same rule as the core run contract: detail holds code names, and only a failed run carries it.
    _require(
        "detail" not in record
        or (
            record["status"] != "ok"
            and _text(record["failure_code"])
            and isinstance(record["detail"], dict)
            and all(
                isinstance(key, str)
                and key.isidentifier()
                and isinstance(value, str)
                and all(part.isidentifier() for part in value.split("."))
                for key, value in record["detail"].items()
            )
        ),
        name,
        "detail must be an object of code names on a run with a failure code",
    )
    _require(isinstance(record.get("output"), dict), name, "output must be an object")
    _require(
        isinstance(record.get("display"), list)
        and all(
            isinstance(block, dict) and isinstance(block.get("title"), str) and isinstance(block.get("text"), str)
            for block in record["display"]
        ),
        name,
        "display must be a list of {title, text} strings",
    )
    _require(
        isinstance(record.get("checks"), list)
        and all(
            isinstance(check, dict)
            and _text(check.get("path"))
            and check.get("op") in OPS
            and "value" in check
            and type(check.get("met")) is bool
            and (check.get("detail") is None or isinstance(check.get("detail"), str))
            for check in record["checks"]
        ),
        name,
        "checks must be a list of {path, op, value, met, detail}",
    )
    _require(isinstance(record.get("calls"), list), name, "calls must be a list")
    for index, call in enumerate(record["calls"]):
        _require(
            isinstance(call, dict)
            and isinstance(call.get("purpose"), str)
            and call.get("mode") in MODES
            and isinstance(call.get("model_served"), str)
            and _number(call.get("ms"))
            and _number(call.get("queue_ms"))
            and type(call.get("attempts")) is int
            and type(call.get("repaired")) is bool
            and isinstance(call.get("prompt_sha256"), str)
            and "failure_code" in call
            and (call["failure_code"] is None or _text(call["failure_code"]))
            and "prompt_parity" in call
            and call["prompt_parity"] in PARITIES
            and isinstance(call.get("wire_model"), str),
            name,
            f"calls[{index}] needs purpose, mode, model_served, wire_model, ms, queue_ms, attempts, "
            "repaired, prompt_sha256, failure_code and prompt_parity",
        )
        settings = call.get("settings")
        _require(
            isinstance(settings, dict)
            and all(key in settings for key in SETTINGS)
            and (settings["reasoning_effort"] is None or isinstance(settings["reasoning_effort"], str))
            and all(settings[key] is None or _number(settings[key]) for key in SETTINGS[1:]),
            name,
            f"calls[{index}].settings needs {', '.join(SETTINGS)}",
        )
        _require(
            call["prompt_parity"] is None or (arm == "production" and call["mode"] == "dry_run"),
            name,
            f"calls[{index}].prompt_parity must be null except on production-arm dry-run calls",
        )
    _require(_number(record.get("wall_ms")), name, "wall_ms must be a number")
    return record


# Messages name the file, the field and a code; they never repeat a supplied value.
def _validate_judgments(value: Any, name: str, run_id: str, case_ids: set[str]) -> dict:
    _require(isinstance(value, dict) and set(value) == {"run_id", "judgments"}, name, "top level: bad_shape")
    _require(value["run_id"] == run_id, name, "run_id: run_id_mismatch")
    _require(isinstance(value["judgments"], dict), name, "judgments: bad_shape")
    for case_id, item in value["judgments"].items():
        _require(case_id in case_ids, name, "judgments: unknown_case_id")
        _require(
            isinstance(item, dict) and set(item) == {"verdict", "label", "note"},
            name,
            f"judgments.{case_id}: bad_shape",
        )
        _require(item["verdict"] in (*VERDICTS, None), name, f"judgments.{case_id}.verdict: unknown_verdict")
        _require(item["label"] in (*PAGE_LABELS, None), name, f"judgments.{case_id}.label: unknown_label")
        _require(
            item["verdict"] is not None or item["label"] is not None, name, f"judgments.{case_id}: no_verdict_or_label"
        )
        _require(isinstance(item["note"], str), name, f"judgments.{case_id}.note: not_a_string")
    return value


# Comparison.

# A path is a tuple of segments: an object key (str), a list index (int), or (id key, id) for a list item
# aligned by its id.


def _leaves_together(values: list[Any]) -> list[dict[tuple, Any]]:
    """One leaf map per JSON value. The values are walked together, so a list at one path aligns the same way in
    every value: by an id key when every list there holds it with unique values, otherwise by position."""
    maps: list[dict[tuple, Any]] = [{} for _ in values]
    _walk(values, (), maps)
    return maps


def _walk(values: list[Any], path: tuple, maps: list[dict[tuple, Any]]) -> None:
    key = _id_key([value for value in values if isinstance(value, list) and value])
    children: dict[Any, list[Any]] = {}
    for index, value in enumerate(values):
        if isinstance(value, dict) and value:
            pairs = value.items()
        elif isinstance(value, list) and value:
            pairs = zip([(key, item[key]) for item in value] if key else range(len(value)), value)
        else:
            if value is not _ABSENT and path:
                maps[index][path] = value
            continue
        for segment, child in pairs:
            children.setdefault(segment, [_ABSENT] * len(values))[index] = child
    for segment, child_values in children.items():
        _walk(child_values, (*path, segment), maps)


def _id_key(lists: list[list]) -> str | None:
    """The first id key that every item of every list holds, with values unique within each list."""
    for key in ID_KEYS:
        if all(
            all(isinstance(item, dict) and type(item.get(key)) in (str, int) for item in items)
            and len({item[key] for item in items}) == len(items)
            for items in lists
        ):
            return key
    return None


def _outcome(record: dict) -> dict:
    """What one run produced: status, failure code and output."""
    return {"status": record["status"], "failure_code": record["failure_code"], "output": record["output"]}


def _path_text(path: tuple) -> str:
    parts = []
    for segment in path:
        if isinstance(segment, int):
            parts.append(f"[{segment}]")
        elif isinstance(segment, tuple):
            parts.append(f"[{segment[0]}={json.dumps(segment[1], ensure_ascii=False)}]")
        elif _PLAIN_KEY.fullmatch(segment):
            parts.append(f".{segment}" if parts else segment)
        else:
            parts.append(f"[{json.dumps(segment, ensure_ascii=False)}]")
    return "".join(parts)


def _canon(value: Any) -> str:
    return "\0absent" if value is _ABSENT else json.dumps(value, sort_keys=True, ensure_ascii=False)


def _ignored(path: tuple) -> bool:
    """Timings and latency never count. An id outside every list is run metadata. Inside a list an id is data: the
    key a list aligns by holds the same value in every run that has the item, so it shows only an added or lost
    item."""
    for index, segment in enumerate(path):
        if not isinstance(segment, str):
            continue
        if segment == "timings" or segment.endswith("_ms") or segment.startswith("latency"):
            return True
        if (segment == "id" or segment.endswith("_id")) and all(isinstance(item, str) for item in path[:index]):
            return True
    return False


def _differing(maps: list[dict[tuple, Any]]) -> list[tuple]:
    """Leaf paths whose values differ across maps from one _leaves_together call, skipping what _ignored skips. An
    empty object or list is not compared at a path where another run holds ignored leaves; the other leaves under
    that path still are."""
    paths = list(dict.fromkeys(path for leaves in maps for path in leaves))
    above_ignored = {path[:end] for path in paths if _ignored(path) for end in range(1, len(path))}
    return [
        path
        for path in paths
        if not _ignored(path)
        and len({_canon(leaves.get(path, _ABSENT)) for leaves in maps}) > 1
        and not (
            path in above_ignored and {_canon(leaves[path]) for leaves in maps if path in leaves} in ({"{}"}, {"[]"})
        )
    ]


def _self_disagrees(unstable: list[tuple]) -> bool:
    """Spec § Repeats and noise: a status, failure code or outcome leaf (move status, judge level, verdict, band,
    outcome type) that moves between repeats. Repeats that fail alike set no flag; text that moves stays in the
    unstable list but sets no flag. A leaf inside a changed file's content is document content, not an outcome leaf."""
    last_keys = [
        next((segment for segment in reversed(path) if isinstance(segment, str)), None)
        for path in unstable
        if not _document_content(path)
    ]
    return ("failure_code",) in unstable or any(key in OUTCOME_KEYS for key in last_keys)


def _document_content(path: tuple) -> bool:
    """A path under files_changed[*].content. Only key segments count; an aligned item's id value can be any text."""
    keys = [segment for segment in path if isinstance(segment, str)]
    return "files_changed" in keys and "content" in keys[keys.index("files_changed") + 1 :]


def _check_key(check: dict) -> tuple[str, str, str]:
    return check["path"], check["op"], _canon(check["value"])


def _assertion_changed(production: list[dict], proposed: list[dict]) -> bool:
    arms = [
        [{_check_key(check): check["met"] for check in record["checks"]} for record in records]
        for records in (production, proposed)
    ]
    keys = {key for records in arms for checks in records for key in checks}
    return any({checks.get(key) for checks in arms[0]} != {checks.get(key) for checks in arms[1]} for key in keys)


def _case_view(runs: dict[str, list[dict]]) -> dict:
    outcomes = {arm: [_outcome(record) for record in runs[arm]] for arm in ARMS}
    # Each comparison walks only the runs it compares, so one irregular run cannot change another pair's alignment.
    first = dict(zip(ARMS, _leaves_together([outcomes["production"][0], outcomes["proposed"][0]])))
    repeats = {arm: _leaves_together(outcomes[arm]) for arm in ARMS}
    unstable = {arm: _differing(repeats[arm]) for arm in ARMS}
    changed = _differing(list(first.values()))
    return {
        "self_disagreement": {arm: _self_disagrees(unstable[arm]) for arm in ARMS},
        "assertion_changed": _assertion_changed(runs["production"], runs["proposed"]),
        "output_changed": bool(changed),
        "text_changed": runs["production"][0]["display"] != runs["proposed"][0]["display"],
        "changed_leaves": changed,
        "unstable_leaves": unstable,
        "outcomes": outcomes,
        "first": first,
        "repeats": repeats,
    }


def _word_diff(old: str, new: str) -> str:
    before, after = _TOKEN.findall(old), _TOKEN.findall(new)
    parts = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if op == "equal":
            parts.append(escape("".join(before[i1:i2])))
            continue
        if i2 > i1:
            parts.append(f"<del>{escape(''.join(before[i1:i2]))}</del>")
        if j2 > j1:
            parts.append(f"<ins>{escape(''.join(after[j1:j2]))}</ins>")
    return "".join(parts)


def _display_diff(production: list[dict], proposed: list[dict]) -> list[tuple[str, str, str, str]]:
    """Pair blocks by title in order; returns (title, plain text, marked text HTML, change), where change is "",
    "changed" or "removed"."""
    remaining = list(production)
    blocks = []
    for block in proposed:
        match = next((item for item in remaining if item["title"] == block["title"]), None)
        if match is None:
            blocks.append((block["title"], block["text"], f"<ins>{escape(block['text'])}</ins>", "changed"))
        else:
            remaining.remove(match)
            change = "changed" if match["text"] != block["text"] else ""
            blocks.append((block["title"], block["text"], _word_diff(match["text"], block["text"]), change))
    blocks.extend(
        (block["title"], block["text"], f"<del>{escape(block['text'])}</del>", "removed") for block in remaining
    )
    return blocks


# Page.


def _value(value: Any) -> str:
    if value is _ABSENT:
        return '<span class="absent">absent</span>'
    text = escape(json.dumps(value, ensure_ascii=False))
    if isinstance(value, str) and len(value) > LONG_TEXT:
        preview = escape(json.dumps(value[:80], ensure_ascii=False)[:-1])
        return f'<details class="long"><summary>{preview}…" · {len(value):,} characters</summary>{text}</details>'
    return text


def _ms(value: float) -> str:
    return f"{round(value):,} ms"


def _badge(text: str, kind: str) -> str:
    return f'<span class="badge {kind}">{escape(text)}</span>'


def _expect_cell(case: dict, view: dict) -> str:
    expect = case["expect"]
    badges = [_badge("hand-written", "hand") if case["origin"] == "hand_written" else _badge("real", "plain")]
    badges += [_badge(f"Self-disagreement: {arm}", "unstable") for arm in ARMS if view["self_disagreement"][arm]]
    if view["assertion_changed"]:
        badges.append(_badge("Assertion changed", "changed"))
    if view["output_changed"]:
        badges.append(_badge("Output changed", "changed"))
    if view["text_changed"]:
        badges.append(_badge("Text changed", "changed"))
    parts = [
        f'<div class="case-id">{escape(case["id"])}</div>',
        f'<div class="badges">{"".join(badges)}</div>',
        f'<div class="today">Production today <span class="label file-label label-{escape(expect["judgment"])}">'
        f'{escape(expect["judgment"])}</span> <span class="label page-label" hidden></span></div>',
    ]
    if expect.get("assertions"):
        items = "".join(
            f"<li><code>{escape(item['path'])}</code> {escape(item['op'])}"
            + (f" <code>{_value(item['value'])}</code>" if "value" in item else "")
            + "</li>"
            for item in expect["assertions"]
        )
        parts.append(f'<h4>Assertions</h4><ul class="plain">{items}</ul>')
    if expect.get("checklist"):
        items = "".join(f"<li>{escape(item)}</li>" for item in expect["checklist"])
        parts.append(f"<h4>Checklist</h4><ul>{items}</ul>")
    if case.get("notes"):
        parts.append(f'<h4>Notes</h4><p class="prose">{escape(case["notes"])}</p>')
    return f'<td class="expect">{"".join(parts)}</td>'


def _call_label(call: dict) -> str:
    """Plain text; callers escape it."""
    if call["mode"] == "live":
        label = call["model_served"] or ("hedge loser" if call["failure_code"] == HEDGE_LOSER else "no model served")
    else:
        label = "dry run"
        label += f" (served {call['model_served']})" if call["model_served"] else ""
    if call["wire_model"] != call["model_served"]:
        label += f" (wire {call['wire_model'] or 'empty'})"
    return label


def _fail(text: str) -> str:
    return f'<span class="fail">{escape(text)}</span>'


def _calls(calls: list[dict], wall_ms: float) -> str:
    """Summary line with failure marks; one row per call with mode, models, parity, failure code and settings."""
    summary = [f"{len(calls)} call{'s' if len(calls) != 1 else ''}"]
    if calls:
        attempts = sum(call["attempts"] for call in calls)
        summary.append(escape(", ".join(dict.fromkeys(_call_label(call) for call in calls))))
        summary += [f"{attempts} attempts"] if attempts > len(calls) else []
        summary += [f"{sum(call['repaired'] for call in calls)} repaired", _ms(sum(call["ms"] for call in calls))]
        queue_ms = sum(call["queue_ms"] for call in calls)
        summary += [f"queue {_ms(queue_ms)}"] if queue_ms > 0 else []
    summary.append(f"wall {_ms(wall_ms)}")
    hedged = sum(call["failure_code"] == HEDGE_LOSER for call in calls)
    failed = sum(bool(call["failure_code"]) for call in calls) - hedged
    differs = sum(call["prompt_parity"] == "differs" for call in calls)
    marks = (
        ([_fail(f"{failed} call{'s' if failed != 1 else ''} failed")] if failed else [])
        + ([f'<span class="hedge">{hedged} hedge loser{"s" if hedged != 1 else ""}</span>'] if hedged else [])
        + ([_fail(f"{differs} parity differs")] if differs else [])
    )
    line = " · ".join(summary) + "".join(f" {mark}" for mark in marks)
    if not calls:
        return f'<div class="calls">{line}</div>'
    rows = []
    for call in calls:
        mode = escape(("live · " if call["mode"] == "live" else "") + _call_label(call))
        items = [f"<code>{escape(call['purpose'])}</code>", mode, _ms(call["ms"])]
        items += [f"queue {_ms(call['queue_ms'])}"] if call["queue_ms"] > 0 else []
        items += [f"{call['attempts']} attempts"] if call["attempts"] != 1 else []
        items += ["repaired"] if call["repaired"] else []
        if call["prompt_parity"] == "differs":
            items.append(_fail("parity differs"))
        elif call["prompt_parity"] is not None:
            items.append(f"parity {escape(call['prompt_parity'])}")
        items += [_fail(call["failure_code"])] if call["failure_code"] not in (None, HEDGE_LOSER) else []
        settings = " · ".join(
            f"{key} {escape(json.dumps(call['settings'][key], ensure_ascii=False))}" for key in SETTINGS
        )
        rows.append(f'<li>{" · ".join(items)}<div class="settings">{settings}</div></li>')
    return f'<details class="calls"><summary>{line}</summary><ul class="call-list">{"".join(rows)}</ul></details>'


def _run_cell(
    case: dict,
    record: dict,
    leaves: dict[tuple, Any],
    display_html: list[tuple[str, str, str, str]] | None,
    highlight: set[tuple],
    mark: str,
) -> str:
    status = escape(record["status"])
    marked = " " + mark if {("status",), ("failure_code",)} & highlight else ""
    parts = [
        f'<div class="status-line{marked}"><span class="status st-{status}">{status}</span>'
        + (f" <code>{escape(record['failure_code'])}</code>" if record["failure_code"] else "")
        + (
            ' <span class="detail">'
            + " · ".join(f"{escape(key)} <code>{escape(value)}</code>" for key, value in record["detail"].items())
            + "</span>"
            if record.get("detail")
            else ""
        )
        + "</div>"
    ]
    # Every lab agent replays one turn on recorded history.
    parts.append('<div class="replay">turn replay on recorded history</div>')
    if record["checks"]:
        parts.append(
            '<ul class="checks">'
            + "".join(
                f'<li class="{"met" if check["met"] else "unmet"}">'
                f'<span class="verdict">{"met" if check["met"] else "not met"}</span> '
                f"<code>{escape(check['path'])}</code> {escape(check['op'])} <code>{_value(check['value'])}</code>"
                + (f' <span class="detail">{escape(check["detail"])}</span>' if check["detail"] else "")
                + "</li>"
                for check in record["checks"]
            )
            + "</ul>"
        )
    blocks = display_html
    if blocks is None:
        blocks = [(block["title"], block["text"], escape(block["text"]), "") for block in record["display"]]
    for title, text, html, change in blocks:
        body = f'<div class="block-text">{html}</div>'
        if len(text) > LONG_BLOCK:
            # A long block, such as a rendered prompt, collapses to its first line; a block the diff marks stays open.
            first = next((line for line in text.splitlines() if line.strip()), "")
            body = (
                f'<details class="long-block"{" open" if change else ""}><summary>{escape(first[:80])}… · '
                f"{len(text):,} characters</summary>{body}</details>"
            )
        parts.append(
            f'<div class="block{" removed" if change == "removed" else ""}">'
            f'<div class="block-title">{escape(title)}</div>{body}</div>'
        )
    parts.append(_calls(record["calls"], record["wall_ms"]))
    # The status line shows status and failure code; the table holds the output leaves.
    rows = [(path[1:], value) for path, value in leaves.items() if path[0] == "output" and len(path) > 1]
    if rows:
        flagged = sum(path in highlight for path in leaves if path[0] == "output")
        parts.append(
            f'<details class="output"><summary>Output · {len(rows)} leaves'
            + (f" · {flagged} {mark}" if flagged else "")
            + '</summary><table class="leaves">'
            + "".join(
                f"<tr{f' class="{mark}"' if ('output', *path) in highlight else ''}>"
                f"<th>{escape(_path_text(path))}</th><td>{_value(value)}</td></tr>"
                for path, value in rows
            )
            + "</table></details>"
        )
    return f'<td class="run">{"".join(parts)}</td>'


def _leaf_table(paths: list[tuple], columns: list[tuple[str, dict]]) -> str:
    head = "<tr><th>Leaf</th>" + "".join(f"<th>{escape(title)}</th>" for title, _ in columns) + "</tr>"
    rows = "".join(
        f"<tr><th>{escape(_path_text(path))}</th>"
        + "".join(f"<td>{_value(leaves.get(path, _ABSENT))}</td>" for _, leaves in columns)
        + "</tr>"
        for path in paths
    )
    return f'<table class="leaf-diff">{head}{rows}</table>'


def _case_body(index: int, case: dict, runs: dict[str, list[dict]], view: dict, repeats: int) -> str:
    cells = [_expect_cell(case, view)]
    for arm in ARMS:
        for repeat, record in enumerate(runs[arm], 1):
            if repeat == 1:
                display = None
                if arm == "proposed":
                    display = _display_diff(runs["production"][0]["display"], record["display"])
                cells.append(
                    _run_cell(case, record, view["first"][arm], display, set(view["changed_leaves"]), "changed")
                )
            else:
                pair = _leaves_together([view["outcomes"][arm][0], view["outcomes"][arm][repeat - 1]])
                cells.append(_run_cell(case, record, pair[1], None, set(_differing(pair)), "unstable"))
    details = []
    if view["changed_leaves"]:
        columns = [(f"{ARM_TITLES[arm]} 1", view["first"][arm]) for arm in ARMS]
        details.append(
            f"<details><summary>Changed leaves · {len(view['changed_leaves'])}</summary>"
            + _leaf_table(view["changed_leaves"], columns)
            + "</details>"
        )
    for arm in ARMS:
        if view["unstable_leaves"][arm]:
            columns = [(f"{ARM_TITLES[arm]} {repeat}", leaves) for repeat, leaves in enumerate(view["repeats"][arm], 1)]
            count = len(view["unstable_leaves"][arm])
            details.append(
                f"<details><summary>Unstable leaves · {arm} · {count}</summary>"
                + _leaf_table(view["unstable_leaves"][arm], columns)
                + "</details>"
            )
    radios = "".join(
        f'<label class="pick"><input type="radio" name="verdict-{index}" value="{verdict}"> {verdict}</label>'
        for verdict in VERDICTS
    )
    labels = "".join(
        f'<button type="button" class="pick" data-label="{label}" aria-pressed="false">{label}</button>'
        for label in PAGE_LABELS
    )
    judgment = (
        f'<fieldset class="judgment"><legend>Judgment</legend><div class="picks">{radios}</div>'
        f'<div class="picks" role="group" aria-labelledby="today-{index}"><span id="today-{index}">Production today'
        f"</span>{labels}</div>"
        f'<label class="note">Note <textarea rows="2"></textarea></label></fieldset>'
    )
    colgroup = '<col class="c-expect">' + '<col class="c-run">' * (2 * repeats)
    head = (
        "<tr><th>Expectation</th>"
        + "".join(f"<th>{ARM_TITLES[arm]} {repeat}</th>" for arm in ARMS for repeat in range(1, repeats + 1))
        + "</tr>"
    )
    # Only the runs scroll sideways; the leaf tables and the judgment stay in view at any width.
    return (
        f'<article class="case" data-case="{escape(case["id"])}"><div class="scroll">'
        f'<table class="cases" style="min-width:{300 + 280 * 2 * repeats}px"><colgroup>{colgroup}</colgroup>'
        f'<thead>{head}</thead><tbody><tr class="runs">{"".join(cells)}</tr></tbody></table></div>'
        f'<div class="foot-grid"><div class="leaf-details">{"".join(details)}</div>{judgment}</div></article>'
    )


def _page(manifest: dict, cases: list[dict], runs: dict[str, dict[str, list[dict]]], judgments: dict) -> str:
    repeats = manifest["repeats"]
    views = {case["id"]: _case_view(runs[case["id"]]) for case in cases}
    counts = {
        arm: {
            status: sum(record["status"] == status for case_runs in runs.values() for record in case_runs[arm])
            for status in STATUSES
        }
        for arm in ARMS
    }
    arms_meta = "".join(
        f"<dt>{ARM_TITLES[arm]}</dt><dd>ref <code>{escape(manifest['arms'][arm]['ref'])}</code> "
        f"sha <code>{escape(manifest['arms'][arm]['sha'])}</code></dd>"
        for arm in ARMS
    )
    count_rows = "".join(
        f"<tr><th>{ARM_TITLES[arm]}</th>"
        + "".join(
            f"<td{'' if counts[arm][status] else ' class="zero"'}>{counts[arm][status]}</td>" for status in STATUSES
        )
        + "</tr>"
        for arm in ARMS
    )
    header = (
        f'<header><h1><span class="muted">Run</span> {escape(manifest["run_id"])}</h1><div class="meta">'
        f"<dl>{arms_meta}<dt>Repeats</dt><dd>{repeats}</dd><dt>Cases</dt><dd>{len(cases)}</dd></dl>"
        f'<div class="counts-wrap"><table class="counts"><tr><th></th>'
        f"{''.join(f'<th>{status}</th>' for status in STATUSES)}</tr>{count_rows}</table></div>"
        "</div></header>"
    )
    present = [agent for agent in AGENTS if any(case["agent"] == agent for case in cases)]
    filters = (
        '<nav class="filters"><label>Agent <select id="f-agent"><option value="">All</option>'
        + "".join(f'<option value="{agent}">{AGENT_TITLES[agent]}</option>' for agent in present)
        + '</select></label><label>Origin <select id="f-origin"><option value="">All</option>'
        '<option value="real">real</option><option value="hand_written">hand-written</option></select></label>'
        '<label><input type="checkbox" id="f-self"> Self-disagreement</label>'
        '<label><input type="checkbox" id="f-assert"> Assertion changed</label>'
        f'<span id="f-count" class="muted">{len(cases)} / {len(cases)}</span><span class="spacer"></span>'
        '<span id="storage-off" class="warn" hidden>Browser storage off: export to keep judgments</span>'
        '<button id="export" type="button">Export judgments</button></nav>'
    )
    sections = []
    index = 0
    for agent in present:
        bodies = []
        for case in (case for case in cases if case["agent"] == agent):
            index += 1
            bodies.append(_case_body(index, case, runs[case["id"]], views[case["id"]], repeats))
        sections.append(
            f'<section class="agent" data-agent="{agent}"><h2>{AGENT_TITLES[agent]} '
            f'<span class="muted">{len(bodies)}</span></h2>{"".join(bodies)}</section>'
        )
    payload = {
        "run_id": manifest["run_id"],
        "judgments": judgments,
        "cases": [
            {
                "id": case["id"],
                "agent": case["agent"],
                "origin": case["origin"],
                "self_disagreement": views[case["id"]]["self_disagreement"],
                "assertion_changed": views[case["id"]]["assertion_changed"],
            }
            for case in cases
        ],
    }
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    return (
        f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>Prompt lab · {escape(manifest['run_id'])}</title><style>{_CSS}</style></head><body>"
        f"{header}{filters}<main>{''.join(sections)}</main>"
        f'<script type="application/json" id="lab-data">{data}</script><script>{_JS}</script></body></html>\n'
    )


_CSS = """
:root{color-scheme:light dark;--bg:#f7f7f5;--panel:#fff;--text:#1c1e1d;--muted:#6b706d;--line:#e2e4e1;
--strong-line:#c9ccc8;--accent:#2f6b5a;--ok:#2e7d4f;--bad:#b23b1e;--warn:#946200;--ins-bg:#d6f0dc;--ins:#124a26;
--del-bg:#f9dcd6;--del:#7a1c12;--changed:#fff0bf;--unstable:#ebe2ff;--hand:#7b3f9e;--chip:#eef0ed}
@media (prefers-color-scheme:dark){:root{--bg:#131514;--panel:#1a1d1b;--text:#e4e7e5;--muted:#9aa19d;--line:#2a2e2c;
--strong-line:#3a3f3c;--accent:#7cc4ad;--ok:#6fcf97;--bad:#f08a6e;--warn:#e0b44c;--ins-bg:#173d24;--ins:#bdf0cb;
--del-bg:#4a1f19;--del:#ffc9bd;--changed:#4a3d0f;--unstable:#352a52;--hand:#d29bf0;--chip:#252927}}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
code,.leaves th,.leaf-diff th,.case-id{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px}
code{overflow-wrap:anywhere}
.muted{color:var(--muted);font-weight:400}
header{padding:20px 24px 14px;border-bottom:1px solid var(--line)}
h1{margin:0 0 10px;font-size:20px;overflow-wrap:anywhere}
h2{margin:0 0 10px;font-size:16px}
h4{margin:12px 0 4px;font-size:11px;letter-spacing:.04em;text-transform:uppercase;color:var(--muted)}
.meta{display:flex;flex-wrap:wrap;gap:12px 40px;align-items:flex-start}
dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 12px;margin:0}
dt{color:var(--muted)}
dd{margin:0;overflow-wrap:anywhere}
.counts-wrap{max-width:100%;overflow-x:auto}
table.counts{border-collapse:collapse}
table.counts th,table.counts td{padding:2px 10px;text-align:right;font-variant-numeric:tabular-nums}
table.counts th,table.counts td.zero{font-weight:500;color:var(--muted)}
.filters{position:sticky;top:0;z-index:5;display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center;
padding:10px 24px;background:var(--bg);border-bottom:1px solid var(--line)}
.filters label{display:inline-flex;gap:6px;align-items:center}
.spacer{flex:1}
select,button,textarea{font:inherit;color:inherit;background:var(--panel);border:1px solid var(--strong-line);
border-radius:6px}
select{padding:3px 6px}
button{padding:5px 12px;cursor:pointer;background:var(--accent);color:var(--bg);border-color:var(--accent);
font-weight:600}
.warn{color:var(--warn);font-weight:600}
section.agent{padding:18px 24px 6px}
.scroll{overflow-x:auto;border:1px solid var(--line);border-radius:8px;background:var(--panel)}
table.cases{border-collapse:separate;border-spacing:0;width:100%;table-layout:fixed}
.c-expect{width:300px}
table.cases thead th{text-align:left;font-weight:600;padding:8px 12px;border-bottom:1px solid var(--strong-line)}
table.cases td{vertical-align:top;padding:12px;border-left:1px solid var(--line)}
table.cases td:first-child{border-left:0}
article.case{margin-bottom:20px}
.case-id{font-weight:700;font-size:14px;overflow-wrap:anywhere}
.badges{display:flex;flex-wrap:wrap;gap:4px;margin:6px 0}
.badge{font-size:11.5px;padding:1px 7px;border-radius:999px;background:var(--chip);white-space:nowrap}
.badge.hand{background:var(--hand);color:var(--panel);font-weight:700}
.badge.plain{color:var(--muted)}
.badge.unstable{background:var(--unstable)}
.badge.changed{background:var(--changed)}
.label{font-weight:600}
.label-good{color:var(--ok)}
.label-bad{color:var(--bad)}
.label-unreviewed{color:var(--muted)}
.file-label.replaced{color:var(--muted);font-weight:400;text-decoration:line-through}
.page-label{padding:0 6px;border:1px solid currentColor;border-radius:4px}
ul{margin:0;padding-left:18px}
ul.plain,ul.checks{list-style:none;padding:0}
ul.plain li,ul.checks li{margin:2px 0}
.prose{margin:0;white-space:pre-wrap;overflow-wrap:anywhere}
.status-line{margin-bottom:6px;padding:2px 4px;border-radius:4px}
.status-line.changed{background:var(--changed)}
.status-line.unstable{background:var(--unstable)}
.status{display:inline-block;font-weight:700;font-size:12px;padding:1px 8px;border-radius:4px;background:var(--chip)}
.st-ok{color:var(--ok)}
.st-failed,.st-harness_error{color:var(--panel);background:var(--bad)}
.st-unavailable{color:var(--panel);background:var(--warn)}
.replay{font-size:12px;color:var(--muted);font-style:italic;margin-bottom:6px}
.checks .verdict{font-weight:700;font-size:12px}
.checks .met .verdict{color:var(--ok)}
.checks .unmet .verdict{color:var(--bad)}
.detail{color:var(--muted)}
.block{margin:10px 0;padding:8px 10px;border:1px solid var(--line);border-radius:6px}
.block.removed{opacity:.75}
.block-title{font-weight:600;font-size:12.5px;margin-bottom:4px}
.block-text{white-space:pre-wrap;overflow-wrap:anywhere}
details.long-block{margin:0}
details.long-block summary{overflow-wrap:anywhere}
details.long-block .block-text{margin-top:4px}
ins{background:var(--ins-bg);color:var(--ins);text-decoration:none;border-radius:2px}
del{background:var(--del-bg);color:var(--del);border-radius:2px}
del+ins{margin-left:2px}
.calls{font-size:12px;color:var(--muted);margin-top:8px}
details.calls summary{font-size:12px}
ul.call-list{list-style:none;padding:0;margin:4px 0 0}
ul.call-list li{margin:2px 0}
ul.call-list .settings{padding-left:12px;overflow-wrap:anywhere}
.fail{display:inline-block;font-weight:700;font-size:11.5px;padding:0 6px;border-radius:4px;color:var(--panel);
background:var(--bad)}
.hedge{display:inline-block;font-size:11.5px;padding:0 6px;border-radius:4px;color:var(--muted);background:var(--chip)}
details.long{margin:0}
details.long summary{font-size:inherit}
details{margin-top:8px}
summary{cursor:pointer;font-size:12.5px;color:var(--muted)}
table.leaves,table.leaf-diff{border-collapse:collapse;width:100%;margin-top:4px;font-size:12.5px}
table.leaves th,table.leaves td,table.leaf-diff th,table.leaf-diff td{padding:2px 6px;
border-bottom:1px solid var(--line);text-align:left;vertical-align:top;overflow-wrap:anywhere;font-weight:400}
table.leaf-diff tr:first-child th{font-weight:600;font-family:inherit}
table.leaves tr{display:block;padding:3px 6px;border-bottom:1px solid var(--line)}
table.leaves th,table.leaves td{display:block;padding:0;border:0}
table.leaves th{color:var(--muted)}
tr.changed{background:var(--changed)}
tr.unstable{background:var(--unstable)}
.absent{color:var(--muted);font-style:italic}
.foot-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(280px,420px);gap:16px;align-items:start;
margin-top:10px}
@media (max-width:640px){.foot-grid{grid-template-columns:minmax(0,1fr)}}
.leaf-details details:first-child{margin-top:0}
fieldset.judgment{margin:0;border:1px solid var(--line);border-radius:8px;padding:8px 12px 10px}
legend{font-weight:600;padding:0 4px}
.picks{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}
.pick{display:inline-flex;align-items:center;gap:4px;padding:3px 10px;border:1px solid var(--strong-line);
border-radius:999px;cursor:pointer}
.pick:has(input:checked){background:var(--accent);color:var(--bg);border-color:var(--accent);font-weight:600}
.pick input{margin:0}
button.pick{background:none;color:inherit;border-color:var(--strong-line);font-weight:400}
.pick[aria-pressed=true]{color:var(--bg);font-weight:600}
.pick[data-label=good][aria-pressed=true]{background:var(--ok);border-color:var(--ok)}
.pick[data-label=bad][aria-pressed=true]{background:var(--bad);border-color:var(--bad)}
.note{display:grid;gap:4px}
textarea{width:100%;padding:6px 8px;resize:vertical}
"""

_JS = """
(() => {
  "use strict";
  const data = JSON.parse(document.getElementById("lab-data").textContent);
  const storageKey = "prompt-lab:judgments:" + data.run_id;
  const verdicts = new Set(["better", "same", "worse", "unsure"]);
  const labels = new Set(["good", "bad"]);
  const storageOff = document.getElementById("storage-off");
  const ownJudgment = (source, id) => {
    if (!source || typeof source !== "object" || !Object.hasOwn(source, id)) return null;
    const item = source[id];
    if (!item || typeof item !== "object" || typeof item.note !== "string") return null;
    if (item.verdict !== null && !verdicts.has(item.verdict)) return null;
    if (item.label !== null && !labels.has(item.label)) return null;
    return { verdict: item.verdict, label: item.label, note: item.note };
  };
  let stored = {};
  try {
    stored = JSON.parse(window.localStorage.getItem(storageKey) || "{}");
  } catch (error) {
    storageOff.hidden = false;
  }
  const state = new Map();
  for (const item of data.cases) {
    const fromStore = ownJudgment(stored, item.id);
    const touched = fromStore && (fromStore.verdict || fromStore.label || fromStore.note);
    const empty = { verdict: null, label: null, note: "" };
    state.set(item.id, touched ? fromStore : ownJudgment(data.judgments, item.id) || empty);
  }
  const save = () => {
    try {
      window.localStorage.setItem(storageKey, JSON.stringify(Object.fromEntries(state)));
    } catch (error) {
      storageOff.hidden = false;
    }
  };

  const rows = new Map();
  for (const row of document.querySelectorAll("article.case")) {
    const id = row.dataset.case;
    const judgment = state.get(id);
    rows.set(id, row);
    for (const radio of row.querySelectorAll("input[type=radio]")) {
      radio.checked = radio.value === judgment.verdict;
      radio.addEventListener("change", () => {
        if (radio.checked) {
          state.get(id).verdict = radio.value;
          save();
        }
      });
    }
    // A label picked here replaces the case file's label in the expectation cell until it is cleared.
    const fileLabel = row.querySelector(".file-label");
    const pageLabel = row.querySelector(".page-label");
    const labelButtons = row.querySelectorAll("button[data-label]");
    const showLabel = () => {
      const label = state.get(id).label;
      for (const button of labelButtons) button.setAttribute("aria-pressed", String(button.dataset.label === label));
      pageLabel.hidden = !label;
      pageLabel.textContent = label || "";
      pageLabel.className = "label page-label" + (label ? " label-" + label : "");
      fileLabel.hidden = label === fileLabel.textContent;
      fileLabel.classList.toggle("replaced", Boolean(label));
    };
    for (const button of labelButtons) {
      button.addEventListener("click", () => {
        const current = state.get(id);
        current.label = current.label === button.dataset.label ? null : button.dataset.label;
        showLabel();
        save();
      });
    }
    showLabel();
    const note = row.querySelector("textarea");
    note.value = judgment.note;
    note.addEventListener("input", () => {
      state.get(id).note = note.value;
      save();
    });
  }

  const agent = document.getElementById("f-agent");
  const origin = document.getElementById("f-origin");
  const selfOnly = document.getElementById("f-self");
  const assertOnly = document.getElementById("f-assert");
  const count = document.getElementById("f-count");
  const applyFilters = () => {
    let shown = 0;
    for (const item of data.cases) {
      const visible = (!agent.value || item.agent === agent.value)
        && (!origin.value || item.origin === origin.value)
        && (!selfOnly.checked || item.self_disagreement.production || item.self_disagreement.proposed)
        && (!assertOnly.checked || item.assertion_changed);
      rows.get(item.id).hidden = !visible;
      if (visible) shown += 1;
    }
    for (const section of document.querySelectorAll("section.agent")) {
      section.hidden = !section.querySelector("article.case:not([hidden])");
    }
    count.textContent = shown + " / " + data.cases.length;
  };
  for (const control of [agent, origin, selfOnly, assertOnly]) control.addEventListener("change", applyFilters);
  applyFilters();

  document.getElementById("export").addEventListener("click", () => {
    const entries = [];
    const missing = [];
    for (const [id, judgment] of state) {
      if (judgment.verdict || judgment.label) {
        entries.push([id, { verdict: judgment.verdict, label: judgment.label, note: judgment.note }]);
      } else if (judgment.note.trim()) missing.push(id);
    }
    if (missing.length) {
      window.alert("Pick a verdict or a Production today label for: " + missing.join(", "));
      return;
    }
    const body = JSON.stringify({ run_id: data.run_id, judgments: Object.fromEntries(entries) }, null, 2) + "\\n";
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([body], { type: "application/json" }));
    link.download = "judgments.json";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 0);
  });
})();
"""
