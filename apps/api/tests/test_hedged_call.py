from concurrent.futures import ThreadPoolExecutor
from queue import Empty, Queue
from threading import Event, Thread

import pytest
from pydantic import BaseModel

from app.providers.hedged_call import HedgeOutcome, hedged_call
from app.providers.llm_call_context import LLMCallAttempt, LLMCallContext, current_llm_call_attempt
from app.services import feedback_assistant


class WorkerStopped(BaseException):
    pass


class Output(BaseModel):
    value: int


@pytest.mark.parametrize("caller", ["direct", "cards", "accounting"])
@pytest.mark.parametrize("role", ["primary", "hedge"])
def test_attempt_abort_reaches_caller_before_timeout(monkeypatch, caller, role):
    stopped = WorkerStopped()
    release = Event()
    outcomes = Queue()
    executor = ThreadPoolExecutor(max_workers=1)

    def abort():
        if current_llm_call_attempt.get().hedge_role == role:
            raise stopped
        assert release.wait(5)
        raise RuntimeError("other_attempt_failed")

    class Provider:
        def evaluate_structured(self, *args, **kwargs):
            abort()

    def call():
        if caller == "accounting" and current_llm_call_attempt.get().hedge_role == role:
            return HedgeOutcome(value=1)
        abort()

    def run():
        try:
            context = LLMCallContext(tenant_id="tenant_a", purpose="test")
            if caller in {"direct", "accounting"}:
                hedged_call(call,
                    after_seconds=0.01, executor=executor, primary_name="test-primary",
                    on_completed=lambda _: pytest.fail("abort reached completion callback"))
            else:
                labels = {"primary_label": "plan", "email_label": "email", "primary_source_label": "request email"}
                data = {"feedback_labels": labels}
                feedback_assistant.call_structured(Provider(), context, "feedback_assistant_cards", "", data, Output, "", [])
        except BaseException as error:
            outcomes.put(error)

    monkeypatch.setattr(feedback_assistant, "CARD_HEDGE_AFTER_SECONDS", 0.01)
    monkeypatch.setattr(feedback_assistant, "_card_hedge_executor", lambda: executor)
    if caller == "accounting":
        monkeypatch.setattr(LLMCallAttempt, "finish", lambda *a, **k: abort())
    # A daemon caller and bounded queue wait also fail safely on the old deadlock.
    thread = Thread(target=run, daemon=True)
    thread.start()
    try:
        try:
            outcome = outcomes.get(timeout=2)
        except Empty:
            pytest.fail("hedged_call did not propagate WorkerStopped within 2 seconds")
        assert outcome is stopped
    finally:
        release.set()
        executor.shutdown(wait=True, cancel_futures=True)
        thread.join(timeout=0.1)
