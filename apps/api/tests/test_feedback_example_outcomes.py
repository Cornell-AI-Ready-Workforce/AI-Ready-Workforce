"""A counted example is one optional suggestion, even across repair and recheck."""
import json
import re

import pytest

from app.services import feedback_chat
from steps_chat_bundle import steps_chat_bundle
from test_feedback_assistant import ObservedSmoke
from test_feedback_chat import chat_context, post, post_and_deliver, reply, reply_job


def example_provider(mode):
    class ExampleSmoke(ObservedSmoke):
        def evaluate_structured(self, prompt, *, context, **kw):
            if context.purpose == "feedback_assistant_chat":
                output = reply()
                if mode != "absent":
                    message = 'Check "PRIVATE QUOTE".' if mode == "quote" else "Draft the sign only."
                    output["suggestion"] = dict(move_id="del_6", kind="message", message=message,
                                                action=None, priority_reason="PRIVATE REASON", fact_refs=[])
                return self._output(json.dumps(output))
            return super().evaluate_structured(prompt, context=context, **kw)

    def change(purpose, data):
        if purpose.endswith("_repair"):
            if mode == "interrupted":
                raise TimeoutError("PRIVATE TIMEOUT")
            if mode in {"quote", "repair"}:
                data["tips"][0]["message"] = "Draft only the sign."
            if mode == "invalid_repair":
                data["tips"] = []
            return
        if mode == "first_timeout" or (mode == "late_timeout" and len(provider.calls) == 3):
            raise TimeoutError("PRIVATE TIMEOUT")
        if mode == "retry_timeout" and len(provider.calls) == 2:
            raise TimeoutError("PRIVATE TIMEOUT")
        if mode == "invalid" or (mode in {"repeat", "retry_timeout"} and len(provider.calls) == 1):
            data["checks"] = []
        elif mode == "gap":
            data["checks"][0]["gap_exists"] = "fail"
        elif mode == "unrepaired" or (mode in {"repair", "unchanged", "interrupted", "invalid_repair", "late_timeout"} and len(provider.calls) == 1):
            data["checks"][0]["rule_met"] = "fail"

    provider = ExampleSmoke(change)
    return provider


@pytest.mark.parametrize("mode,initial,repair,result,calls", [
    ("absent", "none", False, "none", 0),
    ("pass", "accepted", False, "original", 1),
    ("repeat", "invalid", False, "original", 2),
    ("invalid", "invalid", False, "unavailable", 2),
    ("gap", "rejected", False, "withheld", 1),
    ("repair", "rejected", True, "replacement", 3),
    ("quote", "local", True, "replacement", 2),
    ("unchanged", "rejected", True, "unchanged", 3),
    ("unrepaired", "rejected", True, "withheld", 3),
    ("invalid_repair", "rejected", True, "unavailable", 2),
    ("interrupted", "rejected", True, "unavailable", 2),
    ("first_timeout", "interrupted", False, "unavailable", 1),
    ("retry_timeout", "invalid", False, "unavailable", 2),
    ("late_timeout", "rejected", True, "unavailable", 3),
])
def test_counts_track_the_actual_checks_and_hide_the_example(mode, initial, repair, result, calls, caplog):
    caplog.set_level("INFO")
    provider = example_provider(mode)
    data = steps_chat_bundle()
    generated = feedback_chat.generate_reply("PRIVATE PROMPT", tenant_id="tenant_a", session_id="PRIVATE SESSION",
        call_id="PRIVATE CALL", provider=provider, bundle=data, history=[dict(id="q", role="candidate", text="Example?")])
    assert len(provider.calls) == calls and generated.status == "delivered"
    assert generated.example_omitted is (result in {"withheld", "unavailable"})
    assert bool(generated.reply.suggestion) is (result in {"original", "replacement", "unchanged"})
    assert not any("feedback_chat_example_outcome" in r.getMessage() for r in caplog.records)
    outcome = generated.example_outcome
    assert (outcome.first, outcome.repair, outcome.result) == (initial, repair, result)
    assert outcome.elapsed_ms >= 0
    outcome.log(generated.status)
    line, = [r.getMessage() for r in caplog.records if r.getMessage().startswith("feedback_chat_example_outcome ")]
    assert line == (f"feedback_chat_example_outcome reply=delivered first={initial} "
                    f"repair={int(repair)} result={result} ms={outcome.elapsed_ms}")
    assert "PRIVATE" not in repr(outcome) + caplog.text


def test_worker_counts_only_the_committed_reply(client, admin_headers, monkeypatch, caplog):
    context = chat_context(client, admin_headers, monkeypatch)
    provider = example_provider("repair")
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: provider)
    with caplog.at_level("INFO"):
        saved = post_and_deliver(client, context, "Give me an example message.")
    assert saved["reply"]["status"] == "delivered"
    line, = [r.getMessage() for r in caplog.records if r.getMessage().startswith("feedback_chat_example_outcome ")]
    assert re.fullmatch(r"feedback_chat_example_outcome reply=delivered first=rejected repair=1 result=replacement ms=\d+", line)
    assert "example_outcome" not in json.dumps(saved)


def test_worker_distinguishes_late_closure_from_delivered_repair(client, admin_headers, monkeypatch, caplog):
    from app.services.jobs import _execute_job_with_principal

    context = chat_context(client, admin_headers, monkeypatch)
    saved = post(client, context, "Give me an example message.").json()
    job = reply_job(context, saved["reply"]["id"])
    provider = example_provider("repair")
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **_: provider)
    monkeypatch.setattr(feedback_chat, "_closed", lambda *_: True)
    with caplog.at_level("INFO"):
        result = _execute_job_with_principal(job)
        later = _execute_job_with_principal(job)
    assert result["status"] == "failed" and result["failure_code"] == "closed"
    assert later == {"status": "skipped", "reason": "not_pending"}
    line, = [r.getMessage() for r in caplog.records if r.getMessage().startswith("feedback_chat_example_outcome ")]
    assert re.fullmatch(r"feedback_chat_example_outcome reply=failed first=rejected repair=1 result=replacement ms=\d+", line)
