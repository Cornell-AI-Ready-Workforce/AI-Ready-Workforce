from __future__ import annotations

import hashlib
import json
import re
from contextvars import ContextVar
from threading import Condition
from time import perf_counter

from .errors import LabError, safe_error_code
from .guard import is_rate_limit
from .runtime import route_for
from .storage import write_text

ACTIVE_CALL = ContextVar("prompt_lab_call", default=None)
RATE_LIMIT_RECORDED = ContextVar("prompt_lab_rate_limit_recorded", default=False)
PURPOSES = ("candidate_workspace_assistant_turn",)


def call_settings(route, kwargs):
    policy = kwargs.get("retry_policy")
    retries = kwargs.get("num_retries")
    if policy is not None:
        retries = min(1, max(0, policy.max_attempts - 1))
    return dict(
        reasoning_effort=kwargs.get("reasoning_effort") or route["reasoning_effort"],
        request_timeout_seconds=kwargs.get("request_timeout_seconds") or route["request_timeout_seconds"],
        max_retries=route["max_retries"] if retries is None else retries,
        max_output_tokens=kwargs.get("max_output_tokens"),
    )


def is_repair(prompt, purpose):
    return "repair" in purpose or any(marker in prompt for marker in ("\n# Repair evidence\n", "\n# Repair\n"))


class Recorder:
    """Record public provider calls, including failures hidden by an adapter."""

    def __init__(self, provider, factory, agent, *, route=None):
        self.provider, self.factory, self.agent = provider, factory, agent
        self.route = route or route_for(factory.runtime, agent)

    def __getattr__(self, name):
        target = getattr(self.provider, name)
        if not callable(target) or name.startswith("_"):
            return target

        def call(prompt, *args, **kwargs):
            purpose = getattr(kwargs.get("context"), "purpose", name)
            route = self.route
            mode = "dry_run" if self.factory.dry_run else "live"
            canonical = prompt
            for old, new in self.factory.replay_ids.items():
                canonical = canonical.replace(new, old)
            row = dict(
                purpose=purpose,
                mode=mode,
                model_served="",
                ms=0,
                queue_ms=0,
                attempts=1,
                repaired=is_repair(prompt, purpose),
                prompt_sha256=hashlib.sha256(canonical.encode()).hexdigest(),
                failure_code=None,
                prompt_parity=None,
                wire_model=route["route"],
                settings=None,
            )
            with self.factory.lock:
                matched = (
                    self.factory.next_stored(kwargs.get("context"), canonical)
                    if mode == "dry_run" or self.factory.capture_recorded
                    else None
                )
                stored = matched if mode == "dry_run" else None
                if mode == "dry_run":
                    if not stored or not stored.get("raw_response_body"):
                        self.factory.replay_complete = False
                    # Smoke answers cannot establish parity for downstream prompts.
                    if self.factory.arm == "production":
                        row["prompt_parity"] = (
                            parity(canonical, stored) if self.factory.replay_complete else "not_recorded"
                        )
                self.factory.record(row, canonical, kwargs.get("context"), matched)
                self.factory.active += 1
            queued = perf_counter()
            start = None
            token = ACTIVE_CALL.set(row)
            rate_limit_token = RATE_LIMIT_RECORDED.set(False)
            try:
                with self.factory.semaphore:
                    start = perf_counter()
                    row["queue_ms"] = round((start - queued) * 1000)
                    if self.factory.guard is not None and self.factory.guard.reason:
                        self.factory.failure_code = self.factory.failure_code or "guard_stopped"
                        raise LabError("guard_stopped", detail={"guard_reason": self.factory.guard.reason})
                    if stored and stored.get("raw_response_body"):
                        from app.providers.contracts import ProviderOutput

                        body = json.loads(stored["raw_response_body"])
                        if name == "workspace_turn":
                            from app.providers.contracts import (
                                AssistantTurnTextProviderOutput,
                                AssistantTurnToolCallProviderOutput,
                            )
                            from app.providers.litellm_provider import _extract_workspace_turn_wire
                            from .adapters.assistant_state import remap

                            payload = json.loads(
                                _extract_workspace_turn_wire(
                                    body,
                                    allowed_tool_names=frozenset(tool.name for tool in kwargs["tools"]),
                                    preserve_text_whitespace=kwargs.get("continuation_from") is not None,
                                )
                            )
                            cls = (
                                AssistantTurnToolCallProviderOutput
                                if payload["kind"] == "tool_call"
                                else AssistantTurnTextProviderOutput
                            )
                            output = cls(
                                **remap(payload, self.factory.replay_ids),
                                model=route["model"],
                                provider="stored_validation",
                                latency_ms=0,
                                finish_reason=body["choices"][0].get("finish_reason"),
                            )
                        else:
                            output = ProviderOutput(
                                content=body["choices"][0]["message"]["content"],
                                model=route["model"],
                                provider="stored_validation",
                                latency_ms=0,
                            )
                    else:
                        output = target(prompt, *args, **kwargs)
                    if mode == "live":
                        row.update(
                            model_served=getattr(output, "model_served", None) or "",
                            attempts=max(row["attempts"], getattr(output, "attempts", 1)),
                        )
                    if mode == "live" and row["model_served"] not in {route["route"], *route.get("served_models", [])}:
                        self.factory.failure_code = "served_model_mismatch"
                        if self.factory.guard is not None:
                            self.factory.guard.model_mismatch.set()
                        raise LabError("served_model_mismatch")
                return output
            except Exception as error:
                row["failure_code"] = safe_error_code(error)
                if is_rate_limit(error) and self.factory.guard is not None and not RATE_LIMIT_RECORDED.get():
                    self.factory.guard.rate_limited()
                raise
            finally:
                ACTIVE_CALL.reset(token)
                RATE_LIMIT_RECORDED.reset(rate_limit_token)
                row["ms"] = round((perf_counter() - start) * 1000) if start is not None else 0
                if row["settings"] is None:
                    row["settings"] = call_settings(route, kwargs)
                with self.factory.lock:
                    self.factory.active -= 1
                    self.factory.lock.notify_all()

        return call


class ProviderFactory:
    def __init__(self, runtime, agent, *, semaphore, dry_run=False, guard=None, arm="production", save_prompts=False):
        self.runtime, self.agent, self.dry_run, self.guard = runtime, agent, dry_run, guard
        self.entries, self.positions = [], {}
        self.lock = Condition()
        self.active = 0
        self.failure_code = None
        self.semaphore = semaphore
        self.arm = arm
        self.recorded = None
        self.used = set()
        self.replay_complete = True
        self.replay_ids = {}
        self.save_prompts = save_prompts
        self.capture_recorded = save_prompts and arm == "production"
        self.stored_prompts = {}

    @property
    def calls(self):
        return [row for _, row, _ in sorted(self.entries, key=lambda item: item[0])]

    @property
    def prompts(self):
        return [prompt for _, _, prompt in sorted(self.entries, key=lambda item: item[0])]

    def record(self, row, prompt, context, stored=None):
        purpose = row["purpose"]
        position = getattr(context, "dimension", None)
        key = (purpose, position)
        index = self.positions.get(key, 0)
        self.positions[key] = index + 1
        title = purpose + (f" · {position}" if position else "") + (f" · call {index + 1}" if index else "")
        order = (
            PURPOSES.index(purpose) if purpose in PURPOSES else len(PURPOSES),
            purpose,
            position or "",
            index,
        )
        self.entries.append((order, row, dict(title=title, text=prompt)))
        self.capture_stored_prompt(row, prompt, stored)

    def capture_stored_prompt(self, row, prompt, stored):
        if self.capture_recorded and parity(prompt, stored) != "not_recorded":
            from scripts.rescore_export import stored_prompt

            self.stored_prompts[id(row)] = stored_prompt(stored)
        else:
            self.stored_prompts.pop(id(row), None)

    def write_prompts(self, directory):
        if not self.save_prompts:
            return
        for pattern in ("*.rendered.txt", "*.recorded.txt"):
            for path in directory.glob(pattern):
                path.unlink()
        for index, (order, row, prompt) in enumerate(sorted(self.entries, key=lambda item: item[0])):
            name = row["purpose"] + (f"-{order[2]}" if order[2] else "")
            name = f"{index:02d}-" + re.sub(r"[^A-Za-z0-9_-]+", "_", name)
            write_text(directory / f"{name}.rendered.txt", prompt["text"])
            if id(row) in self.stored_prompts:
                write_text(directory / f"{name}.recorded.txt", self.stored_prompts[id(row)])

    def next_stored(self, context, prompt):
        key = (getattr(context, "purpose", None), getattr(context, "dimension", None))
        matches = [
            (index, row)
            for index, row in enumerate(self.recorded or [])
            if index not in self.used and (row.get("purpose"), row.get("dimension")) == key
        ]
        replies = [item for item in matches if item[1].get("raw_response_body")]
        if not replies:
            return None
        # Parallel calls finish out of order; match prompts before using stored order.
        chosen = next((item for item in replies if parity(prompt, item[1]) in {"equal", "reordered"}), None)
        if chosen is None:
            # An incomplete export cannot establish parity through an ordinal fallback.
            if len(replies) != len(matches):
                self.replay_complete = False
            chosen = replies[0]
        self.used.add(chosen[0])
        return chosen[1]

    def drain(self):
        with self.lock:
            self.lock.wait_for(lambda: self.active == 0)

    def __call__(self, kind="evaluator", *, agent=None, **kwargs):
        agent = agent or self.agent
        route = route_for(self.runtime, agent)
        for key in ("request_timeout_seconds", "max_retries"):
            if kwargs.get(key) is not None:
                route[key] = kwargs[key]
        if kind not in {"evaluator", "assistant"}:
            raise LabError("provider_kind_invalid")
        if self.dry_run:
            from app.providers.smoke_provider import SmokeProvider

            provider = SmokeProvider(agent_type=kind)
        else:
            provider = live_provider(kind, route)
        return Recorder(provider, self, agent, route=route)


def live_provider(kind, route):
    from app.providers.litellm_provider import LiteLLMProvider, _default_completion_fn
    from app.providers.llm_call_context import EXCLUDED_SIM_LLM_CALL_CONTEXT

    class LabProvider(LiteLLMProvider):
        def _invoke(self, prompt, *, context=None, **kwargs):
            return super()._invoke(prompt, context=EXCLUDED_SIM_LLM_CALL_CONTEXT, **kwargs)

    def complete(**kwargs):
        row = ACTIVE_CALL.get()
        if row is not None:
            row.update(
                wire_model=kwargs["model"],
                settings=dict(
                    reasoning_effort=kwargs.get("extra_body", {}).get("reasoning_effort", ""),
                    request_timeout_seconds=kwargs["timeout"],
                    max_retries=kwargs["num_retries"],
                    max_output_tokens=kwargs.get("max_tokens"),
                ),
            )
        return _default_completion_fn(**kwargs)

    return LabProvider(
        agent_type=kind,
        model_override=route["model"],
        reasoning_effort=route["reasoning_effort"],
        thinking_budget_tokens=route.get("thinking_budget_tokens"),
        request_timeout_seconds=route["request_timeout_seconds"],
        max_retries=route["max_retries"],
        completion_fn=complete,
        available_models={route["route"]},
        resolved_models_by_supported={route["model"]: route["route"]},
    )


def install_transport_guard(guard):
    from app.providers.litellm_provider import LiteLLMProvider

    # Production emits one retry event per intermediate error and one final error.
    # This sees 429s that succeed on retry, without replacing its retry policy.
    def observe(**fields):
        row = ACTIVE_CALL.get()
        if row is not None:
            row["attempts"] = fields.get("attempts") or fields.get("attempt") or row["attempts"]
        if fields.get("event") in {"llm_call_retry", "llm_call_failed"}:
            limited = (
                fields.get("error_code") == 429
                or is_rate_limit(RuntimeError(str(fields.get("error", ""))))
                or "ratelimit" in str(fields.get("error", "")).lower()
            )
            RATE_LIMIT_RECORDED.set(limited)
            if limited:
                guard.rate_limited()

    LiteLLMProvider._emit_call_log = staticmethod(observe)


def parity(prompt, stored):
    from scripts.rescore_export import stored_prompt

    if stored is None:
        return "not_recorded"
    try:
        recorded = stored_prompt(stored)
    except ValueError, StopIteration, KeyError, TypeError:
        return "not_recorded"
    if prompt == recorded:
        return "equal"
    if not isinstance(recorded, str):
        return "differs"
    rendered_lines, recorded_lines = prompt.split("\n"), recorded.split("\n")
    if len(rendered_lines) != len(recorded_lines):
        return "differs"
    for rendered, recorded in zip(rendered_lines, recorded_lines, strict=True):
        if rendered == recorded:
            continue
        try:
            rendered_value, recorded_value = json.loads(rendered), json.loads(recorded)
        except ValueError:
            return "differs"
        if not isinstance(rendered_value, (dict, list)) or not isinstance(recorded_value, (dict, list)):
            return "differs"
        if rendered_value != recorded_value:
            return "differs"
    return "reordered"
