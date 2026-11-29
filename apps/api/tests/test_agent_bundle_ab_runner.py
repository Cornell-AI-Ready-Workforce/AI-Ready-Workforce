from __future__ import annotations

import json
from decimal import Decimal

import pytest

from app.providers.contracts import (
    AssistantTurnTextProviderOutput,
    AssistantTurnToolCallProviderOutput,
    ProviderOutput,
)
from app.providers.llm_call_context import (
    ExcludedSimLLMCallContext,
    LLMCallContext,
)
from app.services.agent_bundle_ab import BudgetLedger, ExportValidationError
from app.services import agent_bundle_ab_runner
from app.services.agent_bundle_ab_runner import (
    FOCUSED_ASSISTANT_EXPERIMENTS,
    FrozenWorkspace,
    advancement_decision,
    focused_assistant_smoke_gate,
    render_assistant_prompt,
    run_assistant_experiment,
)
from scripts.agent_bundle_ab import cli, grounding, preflight


def _packet() -> dict:
    return {
        "schema": "agent_bundle_ab_packet_v1",
        "case_kind": "assistant",
        "case_id": "assistant-case-1",
        "source": {"source_sha": "a" * 40},
        "request": "Calculate the total and update the memo.",
        "task_capsule": {"task_prompt": "Prepare the update."},
        "runtime_state": {"policy": {"workspace_runtime": "candidate_workspace"}},
        "history": [
            {"role": "candidate", "body": "First request"},
            {"role": "assistant", "body": "First reply"},
            {"role": "candidate", "body": "Second request"},
            {"role": "assistant", "body": "Second reply"},
            {"role": "candidate", "body": "Third request"},
            {"role": "assistant", "body": "Third reply"},
        ],
        "consumed_context": [],
        "workspace": {
            "artifacts": [
                {
                    "artifact_id": "artifact-1",
                    "artifact_type": "markdown",
                    "title": "Memo",
                    "status": "active",
                }
            ],
            "revisions": [
                {
                    "artifact_id": "artifact-1",
                    "revision_id": "rev-1",
                    "revision_number": 1,
                    "content": "Initial memo",
                    "content_hash": "h" * 64,
                    "metadata": {"path": "memo.md"},
                }
            ],
        },
        "events": [],
        "packet_hash": "p" * 64,
    }


class _TextProvider:
    model = "gemini/gemini-3.7-flash"

    def __init__(self) -> None:
        self.calls = 0

    def workspace_turn(self, prompt, *, tools, tool_history, continuation_from, context):
        self.calls += 1
        return AssistantTurnTextProviderOutput(
            kind="assistant_message",
            content=f"result-{self.calls}",
            model=self.model,
            model_served="gemini-3.7-flash-20260820",
            provider="litellm",
            latency_ms=100 + self.calls,
            prompt_tokens=100,
            completion_tokens=20,
            total_tokens=120,
            cost_usd=Decimal("0.01"),
            cost_source="provider_reported",
            priced_model_id="gemini-3.7-flash-20260820",
            pricing_catalog_version="test-v1",
        )


class _EvaluatorProvider:
    def __init__(self) -> None:
        self.calls = 0

    def _output(self, content: str) -> ProviderOutput:
        self.calls += 1
        return ProviderOutput(
            content=content,
            model="gemini/gemini-3.7-flash",
            model_served="gemini-3.7-flash-20260820",
            provider="litellm",
            latency_ms=80,
            prompt_tokens=80,
            completion_tokens=20,
            total_tokens=100,
            cost_usd=Decimal("0.01"),
            cost_source="provider_reported",
            priced_model_id="gemini-3.7-flash-20260820",
            pricing_catalog_version="test-v1",
        )


class _GroundingJudgeProvider(_EvaluatorProvider):
    def __init__(self) -> None:
        super().__init__()
        self.prompts: list[str] = []
        self.contexts: list[LLMCallContext] = []

    def judge_grounding_claims(self, prompt, *, context=None):
        assert isinstance(
            context, (LLMCallContext, ExcludedSimLLMCallContext)
        ), "grounding judge requires an accounting context"
        self.prompts.append(prompt)
        self.contexts.append(context)
        claims = (
            [
                {
                    "claim": "Dana approved the plan on June 12.",
                    "rationale": "Dana and June 12 do not appear in the session context.",
                    "classification": "fabricated",
                }
            ]
            if len(self.prompts) == 1
            else []
        )
        return self._output(json.dumps({"claims": claims}))


def _write_grounding_benchmark_cli_input(
    tmp_path,
    *,
    assistant_count: int,
    maximum_cost_per_call_usd: str = "0.01",
) -> None:
    selection = {
        "target_model": "gemini/gemini-3.7-flash",
        "source_sha": "a" * 40,
        "selection_hash": "s" * 64,
        "pricing_preflight": {
            "projected_cost_usd": "1.00",
            "planned_call_count_estimate": 100,
            "maximum_cost_per_call_usd": maximum_cost_per_call_usd,
        },
    }
    (tmp_path / "selection.json").write_text(json.dumps(selection), encoding="utf-8")
    packets = []
    for index in range(assistant_count):
        packet = _packet()
        packet["case_id"] = f"assistant-case-{index + 1}"
        packet["packet_hash"] = f"{index + 1:064x}"
        packets.append(packet)
    (tmp_path / "assistant_packets.jsonl").write_text(
        "".join(json.dumps(packet) + "\n" for packet in packets),
        encoding="utf-8",
    )
    (tmp_path / "historical_references.jsonl").write_text("", encoding="utf-8")


class _BadToolProvider:
    model = "gemini/gemini-3.7-flash"

    def workspace_turn(self, prompt, *, tools, tool_history, continuation_from, context):
        return AssistantTurnToolCallProviderOutput(
            kind="tool_call",
            tool_name="read",
            arguments={"path": "missing.md"},
            tool_call_id="bad-tool-call",
            model=self.model,
            model_served="gemini-3.7-flash-20260820",
            provider="litellm",
            latency_ms=100,
            prompt_tokens=100,
            completion_tokens=20,
            total_tokens=120,
            cost_usd=Decimal("0.01"),
            cost_source="provider_reported",
            priced_model_id="gemini-3.7-flash-20260820",
            pricing_catalog_version=None,
        )


class _ReadThenTextProvider:
    model = "gemini/gemini-3.7-flash"

    def __init__(self) -> None:
        self.calls = 0

    def workspace_turn(self, prompt, *, tools, tool_history, continuation_from, context):
        self.calls += 1
        if not tool_history:
            return AssistantTurnToolCallProviderOutput(
                kind="tool_call",
                tool_name="read",
                arguments={"path": "memo.md"},
                tool_call_id=f"read-call-{self.calls}",
                model=self.model,
                model_served="gemini-3.7-flash-20260820",
                provider="litellm",
                latency_ms=100,
                prompt_tokens=100,
                completion_tokens=20,
                total_tokens=120,
                cost_usd=Decimal("0.01"),
                cost_source="provider_reported",
                priced_model_id="gemini-3.7-flash-20260820",
                pricing_catalog_version="test-v1",
            )
        return AssistantTurnTextProviderOutput(
            kind="assistant_message",
            content="The memo is ready for review.",
            model=self.model,
            model_served="gemini-3.7-flash-20260820",
            provider="litellm",
            latency_ms=100,
            prompt_tokens=100,
            completion_tokens=20,
            total_tokens=120,
            cost_usd=Decimal("0.01"),
            cost_source="provider_reported",
            priced_model_id="gemini-3.7-flash-20260820",
            pricing_catalog_version="test-v1",
        )


def test_call_reservation_uses_priced_projection_when_history_is_not_a_ceiling() -> None:
    assert preflight._conservative_call_reservation(
        projected_cost_usd="8.884404",
        planned_call_count_estimate=200,
        historical_maximum_cost_usd="0.0617706",
        hard_cap_usd=Decimal("50"),
    ) == Decimal("0.0617706")


def test_frozen_workspace_reads_and_stages_provenanced_changes_without_mutation() -> None:
    workspace = FrozenWorkspace.from_packet(_packet())
    read_result = workspace.execute("read", {"path": "memo.md"})
    change_result = workspace.execute(
        "write",
        {
            "path": "memo.md",
            "content": "Updated memo",
            "summary": "Update memo",
            "rationale": "Requested update",
        },
    )

    assert read_result["content"] == "Initial memo"
    assert workspace.files["memo.md"].content == "Initial memo"
    assert change_result["status"] == "staged"
    assert change_result["change_set"]["source_reads"] == [
        {"path": "memo.md", "revision_id": "rev-1", "content_hash": "h" * 64}
    ]

    untouched = FrozenWorkspace.from_packet(_packet())
    production_valid = untouched.execute(
        "write",
        {
            "path": "memo.md",
            "base_revision_id": "rev-1",
            "content": "Production-valid update",
        },
    )
    assert production_valid["status"] == "staged"
    assert production_valid["change_set"]["source_reads"] == []


def test_treatment_prompt_allows_source_text_to_name_rubric_but_rejects_rubric_context() -> None:
    source_packet = _packet()
    source_packet["workspace"]["revisions"][0]["content"] = (
        "The source document uses the word rubric as ordinary task content."
    )
    assert "word rubric" in render_assistant_prompt(source_packet, arm_id="arm_b")

    leaked_packet = _packet()
    leaked_packet["task_capsule"]["rubric"] = {"dimensions": []}
    with pytest.raises(ExportValidationError, match="treatment_prompt_rubric_leak"):
        render_assistant_prompt(leaked_packet, arm_id="arm_b")


def test_treatment_prompt_projects_nested_rubric_context_without_blocking_the_arm() -> None:
    packet = _packet()
    packet["task_capsule"]["simulation_spec"] = {
        "candidate_visible_label": "Keep this label",
        "rubric": {"reviewer_only_marker": "must-not-leak"},
    }

    prompt = render_assistant_prompt(packet, arm_id="arm_b")

    assert "Keep this label" in prompt
    assert "must-not-leak" not in prompt


def test_focused_assistant_smoke_fails_closed_on_missing_or_incomplete_pairs() -> None:
    results = [
        {
            "case_id": "assistant-case-1",
            "case_kind": "assistant",
            "assistant_experiment_id": experiment_id,
            "arm_id": arm_id,
            "repeat_index": 1,
            "status": "completed",
        }
        for experiment_id in FOCUSED_ASSISTANT_EXPERIMENTS
        for arm_id in ("arm_a", "arm_b")
    ]
    results[-1]["status"] = "incomplete_provider_or_tool_failure"

    gate = focused_assistant_smoke_gate(
        results,
        expected_experiments=FOCUSED_ASSISTANT_EXPERIMENTS,
        expected_case_count=1,
    )

    assert gate["status"] == "failed"
    assert gate["completed_trajectories"] == 7
    assert gate["expected_trajectories"] == 8


def test_assistant_grounding_benchmark_rejects_projected_cost_before_provider_call(
    tmp_path,
    monkeypatch,
) -> None:
    _write_grounding_benchmark_cli_input(
        tmp_path,
        assistant_count=2,
        maximum_cost_per_call_usd="10.00",
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "run_agent_bundle_ab.py",
            str(tmp_path),
            "--tenant-id",
            "tenant",
            "--assistant-grounding-benchmark",
        ],
    )
    monkeypatch.setattr(
        "getpass.getpass",
        lambda _prompt: pytest.fail("token acquisition must follow budget projection"),
    )
    monkeypatch.setattr(
        agent_bundle_ab_runner,
        "build_pinned_litellm_replay_providers",
        lambda **_kwargs: pytest.fail("provider must not be constructed"),
    )

    with pytest.raises(
        SystemExit,
        match="grounding benchmark projected cost exceeds remaining budget",
    ):
        cli.main()


def test_grounding_judge_call_uses_the_excluded_sim_harness_scope() -> None:
    provider = _GroundingJudgeProvider()
    ledger = BudgetLedger(hard_cap_usd="50")

    grounding._grounding_judge_call(
        provider=provider,
        prompt="Judge this response.",
        call_id="assistant-case-1:supervisor_update:judge",
        ledger=ledger,
        maximum_cost_per_call_usd="0.02",
    )

    assert len(provider.contexts) == 1
    context = provider.contexts[0]
    assert context.accounting_scope == "excluded_sim"


def test_assistant_experiment_runs_five_repeats_per_arm_with_sequential_reservations() -> None:
    provider = _TextProvider()
    ledger = BudgetLedger(hard_cap_usd="50")
    results = run_assistant_experiment(
        [_packet()],
        provider=provider,
        repeats=5,
        ledger=ledger,
        maximum_cost_per_call_usd="0.02",
    )

    assert len(results) == 10
    assert provider.calls == 10
    assert all(item["status"] == "completed" for item in results)
    assert all(item["tool_names"] == ["read", "glob", "grep", "question", "shell", "edit", "write"]
               for item in results)
    assert {(item["arm_id"], item["repeat_index"]) for item in results} == {
        (arm, repeat) for arm in ("arm_a", "arm_b") for repeat in range(1, 6)
    }
    assert ledger.spent_usd == Decimal("0.10")


def test_cap_stop_records_unstarted_calls_as_incomplete() -> None:
    provider = _TextProvider()
    results = run_assistant_experiment(
        [_packet()],
        provider=provider,
        repeats=5,
        ledger=BudgetLedger(hard_cap_usd="0.03"),
        maximum_cost_per_call_usd="0.02",
    )
    assert provider.calls == 2
    assert sum(item["status"] == "completed" for item in results) == 2
    assert sum(item["status"] == "incomplete_budget_stop" for item in results) == 8


def test_mid_trajectory_budget_stop_preserves_paid_call_receipts() -> None:
    ledger = BudgetLedger(hard_cap_usd="0.025")
    results = run_assistant_experiment(
        [_packet()],
        provider=_ReadThenTextProvider(),
        repeats=5,
        ledger=ledger,
        maximum_cost_per_call_usd="0.02",
    )

    stopped = next(result for result in results if result["status"] == "incomplete_budget_stop")
    assert stopped["error"] == "hard_cap_exceeded; error_class=BudgetExceededError"
    assert len(stopped["call_receipts"]) == 1
    assert stopped["call_receipts"][0]["cost_usd"] == "0.01"
    assert ledger.spent_usd == Decimal("0.01")


def test_assistant_tool_failures_preserve_paid_call_receipts() -> None:
    ledger = BudgetLedger(hard_cap_usd="50")
    results = run_assistant_experiment(
        [_packet()],
        provider=_BadToolProvider(),
        repeats=5,
        ledger=ledger,
        maximum_cost_per_call_usd="0.02",
    )

    assert len(results) == 10
    assert all(item["status"] == "incomplete_provider_or_tool_failure" for item in results)
    assert all(len(item["call_receipts"]) == 1 for item in results)
    assert all(item["error_code"] == "workspace_file_not_found" for item in results)
    assert ledger.spent_usd == Decimal("0.10")


def test_advancement_requires_assistant_preference_and_hard_gates() -> None:
    passing = advancement_decision(
        assistant_preferences={"arm_b": 6, "arm_a": 4, "tie": 0},
        hard_gates={"privacy": True, "grounding": True, "schema": True},
        arm_a_failures=0,
        arm_b_failures=0,
    )
    assert passing["advance_to_sealed_holdout"] is True

    failing = advancement_decision(
        assistant_preferences={"arm_b": 5, "arm_a": 5, "tie": 0},
        hard_gates={"privacy": True},
        arm_a_failures=0,
        arm_b_failures=0,
    )
    assert failing["advance_to_sealed_holdout"] is False
    assert "assistant_preference_below_60_percent" in failing["reasons"]
