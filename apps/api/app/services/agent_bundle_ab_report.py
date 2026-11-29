from __future__ import annotations

import json
from difflib import SequenceMatcher
from html import escape
from math import isfinite
from typing import Any, Mapping, Sequence


def _text(value: object) -> str:
    return escape(str(value), quote=True)


def _output_text(repeat: Mapping[str, Any]) -> str:
    for key in ("output", "response", "text", "raw_output", "narrative_summary"):
        value = repeat.get(key)
        if value is not None:
            if isinstance(value, (dict, list)):
                return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
            return str(value)
    return "No output recorded."


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except TypeError, ValueError:
        return None
    return number if isfinite(number) else None


def _metric(repeat: Mapping[str, Any], name: str) -> float | None:
    metrics = repeat.get("metrics")
    if name == "tokens":
        for key in ("total_tokens", "tokens"):
            value = _finite_number(repeat.get(key))
            if value is not None:
                return value
        prompt = _finite_number(repeat.get("prompt_tokens"))
        completion = _finite_number(repeat.get("completion_tokens"))
        if prompt is not None or completion is not None:
            return (prompt or 0) + (completion or 0)
    else:
        aliases = {
            "score": ("score", "overall_score"),
            "latency_ms": ("latency_ms", "duration_ms"),
            "cost_usd": ("cost_usd", "estimated_cost_usd"),
        }[name]
        for key in aliases:
            value = _finite_number(repeat.get(key))
            if value is not None:
                return value
    if isinstance(metrics, Mapping):
        return _finite_number(metrics.get(name))
    return None


def _repeat_index(repeat: Mapping[str, Any], fallback: int) -> int:
    value = repeat.get("repeat_index", repeat.get("run_index", fallback))
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else fallback


def _representative_repeat(arm: Mapping[str, Any], repeats: list[Mapping[str, Any]]) -> Mapping[str, Any]:
    if not repeats:
        return {}
    requested = arm.get("medoid_repeat_index", arm.get("representative_repeat_index"))
    if isinstance(requested, int) and not isinstance(requested, bool):
        for fallback, repeat in enumerate(repeats, start=1):
            if _repeat_index(repeat, fallback) == requested:
                return repeat
    for repeat in repeats:
        if repeat.get("is_medoid") is True or repeat.get("representative") is True:
            return repeat
    if len(repeats) < 3:
        return repeats[0]
    outputs = [_output_text(repeat) for repeat in repeats]
    distances = [
        sum(
            1 - SequenceMatcher(None, output, other).ratio()
            for other_index, other in enumerate(outputs)
            if other_index != index
        )
        for index, output in enumerate(outputs)
    ]
    return min(
        enumerate(repeats),
        key=lambda item: (
            distances[item[0]],
            _repeat_index(item[1], item[0] + 1),
        ),
    )[1]


def _repeats(arm: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    value = arm.get("repeats", arm.get("runs", []))
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _range_text(values: list[float], name: str) -> str:
    if not values:
        return "Not recorded"
    low, high = min(values), max(values)
    if name == "latency_ms":
        if low == high:
            return f"{low / 1000:.2f} s"
        return f"{low / 1000:.2f}–{high / 1000:.2f} s"
    if name == "score":
        formatter = lambda value: f"{value:.2f}"
    elif name == "tokens":
        formatter = lambda value: f"{value:,.0f}"
    else:
        formatter = lambda value: f"${value:.4f}"
    if low == high:
        return formatter(low)
    return f"{formatter(low)}–{formatter(high)}"


def _distribution(values: list[float], name: str) -> str:
    if not values:
        return '<span class="muted">No repeat data</span>'
    if name == "score":
        labels = [f"{value:.2f}" for value in values]
    elif name == "latency_ms":
        labels = [f"{value / 1000:.2f}s" for value in values]
    elif name == "tokens":
        labels = [f"{value:,.0f}" for value in values]
    else:
        labels = [f"${value:.4f}" for value in values]
    return "".join(f'<span class="distribution-value">{_text(label)}</span>' for label in labels)


def _evidence_items(repeat: Mapping[str, Any]) -> str:
    tools = repeat.get("tool_calls", repeat.get("tool_invocations", repeat.get("tools", [])))
    changes = repeat.get(
        "change_sets",
        repeat.get("changesets", repeat.get("change_set", [])),
    )
    if isinstance(tools, Mapping):
        tools = [tools]
    if isinstance(changes, Mapping):
        changes = [changes]
    items: list[str] = []
    if isinstance(tools, Sequence) and not isinstance(tools, (str, bytes)):
        for tool in tools:
            if isinstance(tool, Mapping):
                name = tool.get("name", tool.get("tool_name", "Tool"))
                status = tool.get("status")
                suffix = f" · {status}" if status else ""
                items.append(f"<li><strong>{_text(name)}</strong>{_text(suffix)}</li>")
            else:
                items.append(f"<li><strong>{_text(tool)}</strong></li>")
    if isinstance(changes, Sequence) and not isinstance(changes, (str, bytes)):
        for change in changes:
            if isinstance(change, Mapping):
                title = change.get("title", change.get("name", "Change Set"))
                status = change.get("status")
                summary = change.get("summary")
                detail = " · ".join(str(value) for value in (status, summary) if value)
                items.append(
                    f"<li><strong>Change Set: {_text(title)}</strong>"
                    f"{f'<span>{_text(detail)}</span>' if detail else ''}</li>"
                )
            else:
                items.append(f"<li><strong>Change Set</strong><span>{_text(change)}</span></li>")
    if not items:
        return '<p class="muted">No tool or Change Set evidence recorded.</p>'
    return '<ul class="evidence-list">' + "".join(items) + "</ul>"


def _artifact_previews(repeat: Mapping[str, Any]) -> str:
    value = repeat.get("artifact_previews", [])
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return '<p class="muted">No artifact change proposed.</p>'
    previews: list[str] = []
    for preview in value:
        if not isinstance(preview, Mapping):
            continue
        path = str(preview.get("path") or "Artifact")
        before = preview.get("before")
        after = preview.get("after")
        if before is None and after is None:
            continue
        previews.append(
            '<details class="artifact-preview" open>'
            f"<summary>{_text(path)}</summary>"
            '<div class="artifact-comparison">'
            '<section><h5>Before</h5>'
            f'<pre class="output">{_text(before if before is not None else "New artifact")}</pre></section>'
            '<section><h5>Proposed</h5>'
            f'<pre class="output">{_text(after if after is not None else "Removed")}</pre></section>'
            "</div></details>"
        )
    return "".join(previews) or '<p class="muted">No artifact change proposed.</p>'


def _feedback_output(repeat: Mapping[str, Any]) -> str:
    feedback = repeat.get("candidate_feedback")
    if not isinstance(feedback, Mapping):
        return f'<pre class="output representative">{_text(_output_text(repeat))}</pre>'
    sections = (
        ("What you did well", feedback.get("strengths")),
        ("What needs improvement", feedback.get("where_to_grow")),
        ("What to do next", feedback.get("practice_this_month")),
    )
    if not all(isinstance(value, str) and value.strip() for _, value in sections):
        return f'<pre class="output representative">{_text(_output_text(repeat))}</pre>'
    return '<div class="feedback-output">' + "".join(
        f"<section><h5>{_text(label)}</h5><p>{_text(str(value).strip())}</p></section>"
        for label, value in sections
    ) + "</div>"


def _repeat_details(repeats: list[Mapping[str, Any]], *, case_kind: str) -> str:
    details: list[str] = []
    for fallback, repeat in enumerate(repeats, start=1):
        index = _repeat_index(repeat, fallback)
        metrics = []
        for name, label in (
            ("score", "Score"),
            ("latency_ms", "Latency"),
            ("tokens", "Tokens"),
            ("cost_usd", "Cost"),
        ):
            value = _metric(repeat, name)
            if value is not None:
                metrics.append(f"{label}: {_range_text([value], name)}")
        metric_text = " · ".join(metrics) or "No metrics recorded"
        reply_metrics: list[str] = []
        for key, label, formatter in (
            ("response_word_count", "Words", lambda value: str(int(value))),
            ("sentence_count", "Sentences", lambda value: str(int(value))),
            ("mean_sentence_words", "Mean sentence words", lambda value: f"{float(value):.2f}"),
            ("flesch_kincaid_grade", "FKGL", lambda value: f"{float(value):.2f}"),
        ):
            value = repeat.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                reply_metrics.append(f"{label}: {formatter(value)}")
        budget_class = repeat.get("budget_class")
        budget_compliant = repeat.get("budget_compliant")
        if isinstance(budget_class, str) and isinstance(budget_compliant, bool):
            reply_metrics.append(
                f"Budget: {budget_class} · {'pass' if budget_compliant else 'fail'}"
            )
        reply_metric_row = (
            f'<p class="reply-metrics">{_text(" · ".join(reply_metrics))}</p>'
            if reply_metrics
            else ""
        )
        repeat_output = (
            _feedback_output(repeat)
            if case_kind == "feedback"
            else f'<pre class="output">{_text(_output_text(repeat))}</pre>'
        )
        details.append(
            '<details class="repeat">'
            f"<summary>Repeat {index}<span>{_text(metric_text)}</span></summary>"
            f"{reply_metric_row}"
            f"{repeat_output}"
            "<h5>Tools &amp; Change Sets</h5>"
            f"{_evidence_items(repeat)}"
            "</details>"
        )
    return "".join(details) or '<p class="muted">No repeats recorded.</p>'


def _arm_results(case: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    arms = case.get("arms")
    if isinstance(arms, Mapping):
        return {str(arm_id): value for arm_id, value in arms.items() if isinstance(value, Mapping)}
    results = case.get("results")
    if isinstance(results, Sequence) and not isinstance(results, (str, bytes)):
        return {
            str(value.get("arm_id")): value for value in results if isinstance(value, Mapping) and value.get("arm_id")
        }
    return {}


def _arm_panel(
    *,
    case_id: str,
    side: str,
    arm: Mapping[str, Any],
    case_kind: str,
) -> str:
    repeats = _repeats(arm)
    representative = _representative_repeat(arm, repeats)
    metric_values = {
        name: [value for repeat in repeats if (value := _metric(repeat, name)) is not None]
        for name in ("score", "latency_ms", "tokens", "cost_usd")
    }
    metric_cards = "".join(
        '<div class="metric">'
        f"<dt>{label}</dt><dd>{_text(_range_text(metric_values[name], name))}</dd>"
        f'<div class="distribution" aria-label="{_text(label)} repeat distribution">'
        f"{_distribution(metric_values[name], name)}</div></div>"
        for name, label in (
            ("score", "Score"),
            ("latency_ms", "Latency"),
            ("tokens", "Tokens"),
            ("cost_usd", "Cost"),
        )
    )
    output_heading = {
        "assistant": "Assistant response",
        "feedback": "Candidate feedback",
    }.get(case_kind, "Representative medoid output")
    output_label = output_heading
    representative_output = (
        _feedback_output(representative)
        if case_kind == "feedback"
        else f'<pre class="output representative">{_text(_output_text(representative))}</pre>'
    )
    artifact_section = ""
    if case_kind == "assistant":
        artifact_section = (
            "<section><h4>Proposed artifact changes</h4>"
            f"{_artifact_previews(representative)}</section>"
        )
    return (
        f'<article class="arm" data-side="{side}" '
        f'aria-labelledby="{_text(case_id)}-{side}-title">'
        '<header class="arm-header">'
        f'<h3 id="{_text(case_id)}-{side}-title" class="arm-identity" data-side="{side}">'
        f"{side.title()}</h3>"
        f'<span class="repeat-count">{len(repeats)} repeat{"s" if len(repeats) != 1 else ""}</span>'
        "</header>"
        f'<section aria-label="{output_label}">'
        f"<h4>{output_heading}</h4>"
        f"{representative_output}"
        "</section>"
        f"{artifact_section}"
        f'<dl class="metrics">{metric_cards}</dl>'
        "<section><h4>Tools &amp; Change Sets</h4>"
        f"{_evidence_items(representative)}</section>"
        '<section class="repeat-list"><h4>Repeat drill-down</h4>'
        f"{_repeat_details(repeats, case_kind=case_kind)}</section>"
        "</article>"
    )


def _choice_fieldset(*, case_id: str, name: str, legend: str) -> str:
    escaped = _text(case_id)
    return (
        f'<fieldset data-review-field="{_text(name)}"><legend>{_text(legend)}</legend>'
        '<div class="choice-row">'
        f'<label><input type="radio" name="{_text(name)}-{escaped}" value="left"> Left</label>'
        f'<label><input type="radio" name="{_text(name)}-{escaped}" value="right"> Right</label>'
        f'<label><input type="radio" name="{_text(name)}-{escaped}" value="tie"> Tie</label>'
        "</div></fieldset>"
    )


def _review_controls(case_id: str, *, case_kind: str) -> str:
    escaped = _text(case_id)
    evaluator_controls = ""
    preference_legend = "Which complete result is stronger?"
    if case_kind == "evaluator":
        evaluator_controls = _choice_fieldset(
            case_id=case_id,
            name="feedback-usefulness",
            legend="Which candidate feedback is more useful?",
        ) + _choice_fieldset(
            case_id=case_id,
            name="evidence-quality",
            legend="Which evaluation is better grounded?",
        )
    assistant_controls = ""
    if case_kind == "assistant":
        preference_legend = "Which assistant would you choose to continue working with?"
        assistant_controls = _choice_fieldset(
            case_id=case_id,
            name="task-advancement",
            legend="Which result materially advanced the task more?",
        ) + _choice_fieldset(
            case_id=case_id,
            name="next-step-clarity",
            legend="Which result makes the next step clearer?",
        )
    feedback_controls = ""
    if case_kind == "feedback":
        preference_legend = "Which feedback is more useful?"
        feedback_controls = _choice_fieldset(
            case_id=case_id,
            name="feedback-actionability",
            legend="Which feedback gives the more actionable next step?",
        ) + _choice_fieldset(
            case_id=case_id,
            name="feedback-readability",
            legend="Which feedback is easier to read?",
        )
    return (
        '<form class="review-form" autocomplete="off">'
        + _choice_fieldset(
            case_id=case_id,
            name="preference",
            legend=preference_legend,
        )
        + evaluator_controls
        + assistant_controls
        + feedback_controls
        + f'<label class="critical"><input type="checkbox" name="critical-{escaped}"> '
        "Critical issue observed</label>"
        f'<label for="notes-{escaped}">Reviewer notes</label>'
        f'<textarea id="notes-{escaped}" name="notes-{escaped}" rows="4" '
        'placeholder="Record evidence, not arm identity guesses."></textarea>'
        "</form>"
    )


def _json_for_script(value: object) -> str:
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def build_agent_bundle_ab_reveal_payload(
    *,
    manifest: Mapping[str, Any],
    case_results: Sequence[Mapping[str, Any]],
    blind_mapping: Mapping[str, Mapping[str, str]],
) -> dict[str, Any]:
    experiment_id = str(manifest.get("experiment_id") or "agent-bundle-experiment")
    arms_manifest = manifest.get("arms")
    arm_metadata = dict(arms_manifest) if isinstance(arms_manifest, Mapping) else {}
    cases: dict[str, Any] = {}
    for ordinal, case in enumerate(case_results, start=1):
        case_id = str(case.get("case_id") or f"case-{ordinal}")
        mapping = blind_mapping.get(case_id)
        if not isinstance(mapping, Mapping):
            raise ValueError(f"blind_mapping_missing:{case_id}")
        left_id, right_id = mapping.get("left"), mapping.get("right")
        arm_results = _arm_results(case)
        if (
            not isinstance(left_id, str)
            or not isinstance(right_id, str)
            or left_id == right_id
            or left_id not in arm_results
            or right_id not in arm_results
        ):
            raise ValueError(f"blind_mapping_invalid:{case_id}")
        cases[case_id] = {
            "mapping": {"left": left_id, "right": right_id},
            "historical_outputs": case.get("historical_outputs", []),
            "repeat_metrics": {
                arm_id: [
                    {
                        key: repeat[key]
                        for key in (
                            "repeat_index",
                            "response_word_count",
                            "sentence_count",
                            "mean_sentence_words",
                            "flesch_kincaid_grade",
                            "budget_class",
                            "budget_compliant",
                            "evaluated_response_word_count",
                        )
                        if key in repeat
                    }
                    for repeat in _repeats(arm)
                ]
                for arm_id, arm in arm_results.items()
            },
        }
    return {
        "schema": "agent_bundle_ab_reveal_v1",
        "experiment_id": experiment_id,
        "arms": arm_metadata,
        "cases": cases,
        "measurement_metrics": manifest.get("measurement_metrics", {}),
    }


def render_agent_bundle_ab_report(
    *,
    manifest: Mapping[str, Any],
    case_results: Sequence[Mapping[str, Any]],
    blind_mapping: Mapping[str, Mapping[str, str]],
) -> str:
    """Render a self-contained, reviewer-facing blind A/B report."""

    experiment_id = str(manifest.get("experiment_id") or "agent-bundle-experiment")
    title = str(manifest.get("title") or "Agent bundle blind review")
    operator_reveal = build_agent_bundle_ab_reveal_payload(
        manifest=manifest,
        case_results=case_results,
        blind_mapping=blind_mapping,
    )
    case_sections: list[str] = []

    for ordinal, case in enumerate(case_results, start=1):
        case_id = str(case.get("case_id") or f"case-{ordinal}")
        case_kind = str(case.get("case_kind") or "case")
        mapping = operator_reveal["cases"][case_id]["mapping"]
        left_id, right_id = mapping.get("left"), mapping.get("right")
        arm_results = _arm_results(case)
        assert isinstance(left_id, str) and isinstance(right_id, str)
        case_title = str(case.get("title") or case_id)
        request = case.get("request", case.get("prompt"))
        request_html = f'<p class="request"><strong>Request</strong>{_text(request)}</p>' if request is not None else ""
        case_sections.append(
            f'<section class="case" data-case-id="{_text(case_id)}" data-case-kind="{_text(case_kind)}" '
            f'aria-labelledby="case-{ordinal}-title">'
            '<header class="case-header">'
            f'<div><span class="eyebrow">Case {ordinal} · {_text(case.get("case_kind", "case"))}</span>'
            f'<h2 id="case-{ordinal}-title">{_text(case_title)}</h2></div>'
            f"<code>{_text(case_id)}</code></header>{request_html}"
            '<div class="comparison">'
            + _arm_panel(
                case_id=case_id,
                side="left",
                arm=arm_results[left_id],
                case_kind=case_kind,
            )
            + _arm_panel(
                case_id=case_id,
                side="right",
                arm=arm_results[right_id],
                case_kind=case_kind,
            )
            + "</div>"
            + _review_controls(case_id, case_kind=case_kind)
            + '<section class="history" hidden><h3>Historical outputs</h3>'
            '<div class="history-content"></div></section>'
            "</section>"
        )
    report_data = {"experiment_id": experiment_id}
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_text(title)}</title>
<style>
:root {{
  color-scheme: light dark;
  --bg: #f7f4ec; --surface: #fffdf8; --surface-2: #f2ede2;
  --text: #33312c; --muted: #6b655b; --border: #e5dfd2;
  --accent: #155e56; --accent-soft: #d4e7e3; --danger: #b3261e;
  --shadow: 0 10px 28px rgba(21, 94, 86, .08);
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--bg); color: var(--text); font: 15px/1.55 system-ui, sans-serif; }}
button, input, textarea {{ font: inherit; }}
button {{ min-height: 44px; padding: .68rem 1rem; border: 1px solid var(--border); border-radius: .25rem; background: var(--surface); color: var(--text); cursor: pointer; }}
button.primary {{ background: var(--accent); border-color: var(--accent); color: white; }}
button:disabled {{ cursor: not-allowed; opacity: .65; }}
:focus-visible {{ outline: 3px solid var(--accent); outline-offset: 3px; }}
.skip-link {{ position: fixed; top: .5rem; left: .5rem; z-index: 10; transform: translateY(-160%); background: var(--surface); padding: .65rem; }}
.skip-link:focus {{ transform: none; }}
.page-header, main {{ width: min(1500px, calc(100% - 3rem)); margin-inline: auto; }}
.page-header {{ display: flex; align-items: end; justify-content: space-between; gap: 1rem; padding: 2rem 0 1.25rem; }}
.page-header h1, .case h2, .arm h3, .arm h4 {{ margin: 0; }}
.page-header p, .request {{ color: var(--muted); }}
.actions {{ display: flex; flex-wrap: wrap; gap: .6rem; }}
.status {{ min-height: 1.5rem; color: var(--muted); margin: 0; }}
.case {{ margin: 0 0 2rem; padding: 1.25rem; border: 1px solid var(--border); border-radius: .85rem; background: var(--surface); box-shadow: var(--shadow); }}
.case-header, .arm-header {{ display: flex; justify-content: space-between; align-items: start; gap: 1rem; }}
.eyebrow {{ color: var(--accent); font-size: .78rem; font-weight: 750; letter-spacing: .07em; text-transform: uppercase; }}
code, .repeat-count, .distribution-value {{ padding: .18rem .42rem; border-radius: .35rem; background: var(--surface-2); color: var(--muted); }}
.request {{ display: grid; gap: .25rem; padding: .75rem 1rem; border: 1px solid var(--border); background: var(--surface-2); }}
.comparison {{ display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 1rem; margin-top: 1rem; }}
.arm {{ min-width: 0; padding: 1rem; border: 1px solid var(--border); border-radius: .7rem; background: var(--surface-2); }}
.arm section, .metrics, .repeat-list {{ margin-top: 1rem; }}
.output {{ margin: .5rem 0 0; padding: .9rem; border: 1px solid var(--border); border-radius: .55rem; background: var(--surface); color: var(--text); white-space: pre-wrap; overflow-wrap: anywhere; font: .9rem/1.55 ui-monospace, monospace; }}
.representative {{ min-height: 8rem; }}
.feedback-output {{ display: grid; gap: .65rem; margin-top: .5rem; }}
.feedback-output section {{ margin: 0; padding: .85rem; border: 1px solid var(--border); border-radius: .55rem; background: var(--surface); }}
.feedback-output h5 {{ margin: 0 0 .3rem; font-size: .82rem; color: var(--accent); }}
.feedback-output p {{ margin: 0; }}
.metrics {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .55rem; }}
.metric {{ padding: .65rem; border: 1px solid var(--border); border-radius: .5rem; background: var(--surface); }}
.metric dt {{ color: var(--muted); font-size: .78rem; font-weight: 700; text-transform: uppercase; }}
.metric dd {{ margin: .08rem 0 .45rem; font-size: 1.05rem; font-weight: 700; }}
.distribution {{ display: flex; flex-wrap: wrap; gap: .25rem; }}
.distribution-value {{ font-size: .72rem; }}
.evidence-list {{ display: grid; gap: .35rem; padding-left: 1.2rem; }}
.evidence-list li span {{ display: block; color: var(--muted); }}
.artifact-preview {{ margin-top: .45rem; border: 1px solid var(--border); border-radius: .5rem; background: var(--surface); }}
.artifact-preview summary {{ padding: .7rem; cursor: pointer; font-weight: 700; }}
.artifact-comparison {{ display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: .7rem; padding: 0 .7rem .7rem; }}
.artifact-comparison h5 {{ margin: 0; }}
.muted {{ color: var(--muted); }}
.repeat {{ margin-top: .45rem; border: 1px solid var(--border); border-radius: .5rem; background: var(--surface); }}
.repeat summary {{ display: flex; justify-content: space-between; gap: .75rem; padding: .7rem; cursor: pointer; font-weight: 700; }}
.repeat summary span {{ color: var(--muted); font-size: .8rem; font-weight: 500; text-align: right; }}
.repeat[open] {{ padding-bottom: .75rem; }}
.repeat[open] > :not(summary) {{ margin-inline: .75rem; }}
.reply-metrics {{ margin: .55rem 0 0; color: var(--muted); font-size: .8rem; }}
.review-form {{ display: grid; gap: .85rem; margin-top: 1rem; padding: 1rem; border: 1px solid var(--border); border-radius: .65rem; }}
fieldset {{ margin: 0; padding: 0; border: 0; }}
legend {{ margin-bottom: .5rem; font-weight: 750; }}
.choice-row {{ display: flex; flex-wrap: wrap; gap: .55rem; }}
.choice-row label, .critical {{ display: flex; align-items: center; gap: .45rem; min-height: 44px; padding: .45rem .7rem; border: 1px solid var(--border); border-radius: .45rem; }}
input[type="radio"], input[type="checkbox"] {{ width: 1.15rem; height: 1.15rem; accent-color: var(--accent); }}
textarea {{ width: 100%; padding: .7rem; border: 1px solid var(--border); border-radius: .45rem; background: var(--surface); color: var(--text); resize: vertical; }}
.history {{ margin-top: 1rem; padding: 1rem; border: 2px solid var(--danger); border-radius: .65rem; }}
.history-output {{ margin-top: .75rem; }}
@media (max-width: 1024px) {{
  .page-header, main {{ width: min(100% - 2rem, 980px); }}
  .comparison {{ grid-template-columns: 1fr; }}
}}
@media (max-width: 640px) {{
  body {{ font-size: 14px; }}
  .page-header, main {{ width: min(100% - 1rem, 390px); }}
  .page-header, .case-header, .arm-header {{ align-items: stretch; flex-direction: column; }}
  .case {{ padding: .8rem; }}
  .metrics {{ grid-template-columns: 1fr; }}
  .artifact-comparison {{ grid-template-columns: 1fr; }}
  .choice-row {{ display: grid; grid-template-columns: 1fr; }}
  .repeat summary {{ align-items: start; flex-direction: column; }}
  .repeat summary span {{ text-align: left; }}
  .actions button {{ flex: 1 1 100%; }}
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: #161511; --surface: #1e1c17; --surface-2: #26231c;
    --text: #e9e6de; --muted: #a09a8d; --border: #2f2c24;
    --accent: #5eb3a5; --accent-soft: #244842; --danger: #e5837b;
    --shadow: 0 12px 30px rgba(0, 0, 0, .25);
  }}
  button.primary {{ color: #10201c; }}
}}
</style>
</head>
<body>
<a class="skip-link" href="#review">Skip to review</a>
<header class="page-header">
  <div><span class="eyebrow">Blind A/B review</span><h1>{_text(title)}</h1>
  <p>{len(case_sections)} case{"s" if len(case_sections) != 1 else ""} · identities hidden until reveal</p></div>
  <div><div class="actions"><button class="primary" id="download-review" type="button">Download review JSON</button>
  <input id="reveal-file" type="file" accept="application/json" hidden>
  <button id="reveal-identities" type="button">Reveal identities</button></div>
  <p class="status" id="review-status" aria-live="polite"></p></div>
</header>
<main id="review">{"".join(case_sections)}</main>
<script id="report-data" type="application/json">{_json_for_script(report_data)}</script>
<script>
(() => {{
  "use strict";
  const data = JSON.parse(document.getElementById("report-data").textContent);
  const storageKey = `agent-bundle-ab-review:${{data.experiment_id}}`;
  const caseElements = [...document.querySelectorAll(".case[data-case-id]")];
  const status = document.getElementById("review-status");

  const readState = () => {{
    try {{ return JSON.parse(localStorage.getItem(storageKey) || "{{}}"); }}
    catch (_error) {{ return {{}}; }}
  }};
  const caseReview = (section) => {{
    const caseId = section.dataset.caseId;
    const selected = (name) => section.querySelector(`input[name="${{name}}-${{CSS.escape(caseId)}}"]:checked`)?.value || null;
    return {{
      case_id: caseId,
      preference: selected("preference"),
      task_advancement: section.dataset.caseKind === "assistant" ? selected("task-advancement") : null,
      next_step_clarity: section.dataset.caseKind === "assistant" ? selected("next-step-clarity") : null,
      feedback_actionability: section.dataset.caseKind === "feedback" ? selected("feedback-actionability") : null,
      feedback_readability: section.dataset.caseKind === "feedback" ? selected("feedback-readability") : null,
      feedback_usefulness: section.dataset.caseKind === "evaluator" ? selected("feedback-usefulness") : null,
      evidence_quality: section.dataset.caseKind === "evaluator" ? selected("evidence-quality") : null,
      critical_issue: section.querySelector(`input[name="critical-${{CSS.escape(caseId)}}"]`).checked,
      notes: section.querySelector(`textarea[name="notes-${{CSS.escape(caseId)}}"]`).value.trim()
    }};
  }};
  const save = () => {{
    const reviews = Object.fromEntries(caseElements.map((section) => {{
      const review = caseReview(section);
      return [review.case_id, review];
    }}));
    localStorage.setItem(storageKey, JSON.stringify({{ reviews }}));
    status.textContent = "Review saved in this browser.";
  }};
  const saved = readState().reviews || {{}};
  for (const section of caseElements) {{
    const review = saved[section.dataset.caseId];
    for (const [field, name] of [["preference", "preference"], ["task_advancement", "task-advancement"], ["next_step_clarity", "next-step-clarity"], ["feedback_actionability", "feedback-actionability"], ["feedback_readability", "feedback-readability"], ["feedback_usefulness", "feedback-usefulness"], ["evidence_quality", "evidence-quality"]]) {{
      if (review?.[field]) {{
        const radio = section.querySelector(`input[name="${{name}}-${{CSS.escape(section.dataset.caseId)}}"][value="${{CSS.escape(review[field])}}"]`);
        if (radio) radio.checked = true;
      }}
    }}
    section.querySelector(`input[name="critical-${{CSS.escape(section.dataset.caseId)}}"]`).checked = Boolean(review?.critical_issue);
    section.querySelector(`textarea[name="notes-${{CSS.escape(section.dataset.caseId)}}"]`).value = review?.notes || "";
    section.addEventListener("change", save);
    section.querySelector("textarea").addEventListener("input", save);
  }}

  document.getElementById("download-review").addEventListener("click", () => {{
    const payload = {{
      schema: "agent_bundle_ab_blind_review_v1",
      experiment_id: data.experiment_id,
      blinded: true,
      exported_at: new Date().toISOString(),
      reviews: caseElements.map(caseReview)
    }};
    const blob = new Blob([JSON.stringify(payload, null, 2) + "\\n"], {{ type: "application/json" }});
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    const safeExperimentId = String(data.experiment_id).replace(/[^a-zA-Z0-9._-]+/g, "-");
    link.download = `${{safeExperimentId}}-blind-review.json`;
    link.click();
    URL.revokeObjectURL(link.href);
    status.textContent = "Blind review JSON downloaded.";
  }});

  const identityLabel = (revealData, armId) => {{
    const arm = revealData.arms[armId] || {{}};
    const detail = [arm.label || armId, arm.version].filter(Boolean).join(" · ");
    return detail || armId;
  }};
  const validateReveal = (revealData) => {{
    if (revealData?.schema !== "agent_bundle_ab_reveal_v1" || revealData.experiment_id !== data.experiment_id) {{
      throw new Error("reveal_file_mismatch");
    }}
    for (const section of caseElements) {{
      const caseData = revealData.cases?.[section.dataset.caseId];
      if (!caseData || !caseData.mapping?.left || !caseData.mapping?.right) throw new Error("reveal_case_missing");
      if (!revealData.arms?.[caseData.mapping.left] || !revealData.arms?.[caseData.mapping.right]) {{
        throw new Error("reveal_arm_missing");
      }}
    }}
    return revealData;
  }};
  const revealIdentity = (revealData) => {{
    for (const section of caseElements) {{
      const caseData = revealData.cases[section.dataset.caseId];
      for (const side of ["left", "right"]) {{
        section.querySelector(`.arm-identity[data-side="${{side}}"]`).textContent = `${{side[0].toUpperCase() + side.slice(1)}} — ${{identityLabel(revealData, caseData.mapping[side])}}`;
      }}
      const history = section.querySelector(".history");
      const content = history.querySelector(".history-content");
      const outputs = Array.isArray(caseData.historical_outputs) ? caseData.historical_outputs : [caseData.historical_outputs];
      for (const item of outputs.filter(Boolean)) {{
        const wrapper = document.createElement("article");
        wrapper.className = "history-output";
        const heading = document.createElement("h4");
        const output = document.createElement("pre");
        output.className = "output";
        heading.textContent = typeof item === "object" ? (item.label || "Historical output") : "Historical output";
        output.textContent = typeof item === "object" ? (item.output ?? item.response ?? JSON.stringify(item, null, 2)) : String(item);
        wrapper.append(heading, output);
        content.append(wrapper);
      }}
      if (!outputs.filter(Boolean).length) content.textContent = "No historical output supplied.";
      history.hidden = false;
    }}
    const button = document.getElementById("reveal-identities");
    button.disabled = true;
    status.textContent = "Arm identities and historical outputs revealed.";
  }};
  const revealFile = document.getElementById("reveal-file");
  document.getElementById("reveal-identities").addEventListener("click", () => revealFile.click());
  revealFile.addEventListener("change", async () => {{
    const file = revealFile.files?.[0];
    if (!file) return;
    try {{
      revealIdentity(validateReveal(JSON.parse(await file.text())));
    }} catch (_error) {{
      status.textContent = "Reveal file does not match this report.";
    }} finally {{
      revealFile.value = "";
    }}
  }});
}})();
</script>
</body>
</html>"""
