from __future__ import annotations


import pytest

from app.services.agent_bundle_ab_report import (
    build_agent_bundle_ab_reveal_payload,
    render_agent_bundle_ab_report,
)


def _manifest() -> dict[str, object]:
    return {
        "experiment_id": "agent-bundle-2026-08-29",
        "title": "Agent bundle blind review",
        "generated_at": "2026-08-29T18:00:00Z",
        "arms": {
            "arm_a": {
                "label": "Historical prompt",
                "version": "assistant-v4",
            },
            "arm_b": {
                "label": "Layered prompt + tools",
                "version": "assistant-v5",
            },
        },
    }


def _case_results() -> list[dict[str, object]]:
    return [
        {
            "case_id": "assistant-case-1",
            "case_kind": "assistant",
            "title": "Revise a launch memo",
            "request": "Use the source pack and update the memo.",
            "historical_outputs": [
                {
                    "label": "Production assistant output",
                    "output": "The earlier assistant drafted a shorter memo.",
                }
            ],
            "arms": {
                "arm_a": {
                    "medoid_repeat_index": 2,
                    "repeats": [
                        {
                            "repeat_index": 1,
                            "output": "First baseline response",
                            "score": 0.42,
                            "latency_ms": 900,
                            "prompt_tokens": 100,
                            "completion_tokens": 20,
                            "cost_usd": 0.011,
                            "tool_calls": [{"name": "read", "status": "completed"}],
                            "change_sets": [],
                        },
                        {
                            "repeat_index": 2,
                            "output": "Representative baseline response",
                            "score": 0.58,
                            "latency_ms": 1100,
                            "total_tokens": 130,
                            "cost_usd": 0.013,
                            "tool_calls": [
                                {"name": "read", "status": "completed"},
                                {"name": "question", "status": "completed"},
                                {"tool_name": "todo", "status": "completed"},
                            ],
                            "change_sets": [
                                {
                                    "title": "Memo revision",
                                    "status": "allowed",
                                    "summary": "Updated the launch recommendation.",
                                }
                            ],
                            "artifact_previews": [
                                {
                                    "path": "memo.md",
                                    "before": "Initial recommendation",
                                    "after": "Verified launch recommendation",
                                }
                            ],
                        },
                        {
                            "repeat_index": 3,
                            "output": "Third baseline response",
                            "score": 0.51,
                            "latency_ms": 1000,
                            "total_tokens": 125,
                            "cost_usd": 0.012,
                            "tool_calls": [],
                            "change_sets": [],
                        },
                    ],
                },
                "arm_b": {
                    "repeats": [
                        {
                            "repeat_index": 1,
                            "output": "Treatment response with verification",
                            "score": 0.71,
                            "latency_ms": 1300,
                            "total_tokens": 150,
                            "cost_usd": 0.016,
                            "tool_calls": [{"name": "grep", "status": "completed"}],
                            "change_sets": [
                                {
                                    "title": "Verified memo",
                                    "status": "pending",
                                    "summary": "Proposed a sourced change.",
                                }
                            ],
                        },
                        {
                            "repeat_index": 2,
                            "output": "Treatment response with verification and citations",
                            "score": 0.75,
                            "latency_ms": 1400,
                            "total_tokens": 160,
                            "cost_usd": 0.018,
                            "tool_calls": [{"name": "grep", "status": "completed"}],
                            "change_sets": [],
                        },
                    ],
                },
            },
        }
    ]


def _render() -> str:
    return render_agent_bundle_ab_report(
        manifest=_manifest(),
        case_results=_case_results(),
        blind_mapping={
            "assistant-case-1": {"left": "arm_b", "right": "arm_a"},
        },
    )


def test_report_stays_blind_until_reveal_and_uses_supplied_mapping() -> None:
    html = _render()

    assert "Historical prompt" not in html
    assert "Layered prompt + tools" not in html
    assert "Production assistant output" not in html
    assert 'data-arm-id=' not in html
    assert '"mapping"' not in html
    assert "Left" in html
    assert "Right" in html
    assert "Treatment response with verification" in html
    assert "Representative baseline response" in html
    assert "<strong>todo</strong> · completed" in html
    assert html.index("Treatment response with verification") < html.index(
        "Representative baseline response"
    )
    assert 'id="reveal-file"' in html
    assert 'id="reveal-identities"' in html
    assert "revealIdentity" in html

    reveal = build_agent_bundle_ab_reveal_payload(
        manifest=_manifest(),
        case_results=_case_results(),
        blind_mapping={"assistant-case-1": {"left": "arm_b", "right": "arm_a"}},
    )
    assert reveal["schema"] == "agent_bundle_ab_reveal_v1"
    assert reveal["arms"]["arm_a"]["label"] == "Historical prompt"
    assert reveal["cases"]["assistant-case-1"]["mapping"] == {
        "left": "arm_b",
        "right": "arm_a",
    }
    assert reveal["cases"]["assistant-case-1"]["historical_outputs"][0]["output"] == (
        "The earlier assistant drafted a shorter memo."
    )


@pytest.mark.parametrize(
    "mapping, error",
    [
        ({}, "blind_mapping_missing:assistant-case-1"),
        (
            {"assistant-case-1": {"left": "arm_a", "right": "arm_a"}},
            "blind_mapping_invalid:assistant-case-1",
        ),
    ],
)
def test_report_requires_a_complete_two_arm_mapping(
    mapping: dict[str, dict[str, str]],
    error: str,
) -> None:
    with pytest.raises(ValueError, match=error):
        render_agent_bundle_ab_report(
            manifest=_manifest(),
            case_results=_case_results(),
            blind_mapping=mapping,
        )
