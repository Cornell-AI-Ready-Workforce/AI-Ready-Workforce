"""Run an identical second attempt when a validated model call is slow."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
import json
import logging
from queue import Empty, Queue
from threading import Event, Lock, Thread
from time import perf_counter
from uuid import uuid4

from app.providers.llm_call_context import LLMCallAttempt, current_llm_call_attempt


@dataclass
class HedgeOutcome[T]:
    value: T | None = None
    error: BaseException | None = None


def hedged_call[T](call: Callable[[], HedgeOutcome[T]], *, after_seconds: float,
                   executor: ThreadPoolExecutor, primary_name: str,
                   on_completed: Callable[[HedgeOutcome[T]], None] | None = None) -> HedgeOutcome[T]:
    completed: Queue[tuple[str, bool, HedgeOutcome[T]]] = Queue()
    winner_lock = Lock()
    winner_chosen = False
    winner_event = Event()
    trace_id = str(uuid4())
    hedge_submitted_at = None

    def log_hedge(event):
        logging.getLogger("aiw.llm").info(json.dumps({
            "event": event, "hedge_role": "hedge", "trace_id": trace_id,
            "queue_wait_ms": max(0, round((perf_counter() - hedge_submitted_at) * 1000)),
        }))

    def cancel_hedge():
        if hedge_future is not None and hedge_future.cancel():
            log_hedge("llm_hedge_cancelled")
            return True
        return False

    def run(role):
        nonlocal winner_chosen
        if role == "hedge":
            if winner_event.is_set():
                log_hedge("llm_hedge_cancelled")
                return
            log_hedge("llm_hedge_started")
        accounting = LLMCallAttempt(hedge_role=role, winner_event=winner_event, trace_id=trace_id)
        token = current_llm_call_attempt.set(accounting)
        try:
            try:
                outcome = call()
            except BaseException as exc:
                outcome = HedgeOutcome(error=exc)
            with winner_lock:
                winner = outcome.error is None and not winner_chosen
                winner_chosen = winner_chosen or winner
                if winner:
                    winner_event.set()
            try:
                accounting.finish(winner=winner)
            except BaseException as exc:
                if outcome.error is None or isinstance(outcome.error, Exception):
                    outcome.error = exc
            completed.put((role, winner, outcome))
        finally:
            current_llm_call_attempt.reset(token)

    # The caller may occupy a pool slot; neither attempt needs it, and a losing
    # primary must not hold up that pool's shutdown.
    Thread(target=copy_context().run, args=(run, "primary"), daemon=True, name=primary_name).start()
    hedge_future = None
    try:
        outcome = completed.get(timeout=after_seconds)
    except Empty:
        hedge_submitted_at = perf_counter()
        hedge_future = executor.submit(copy_context().run, run, "hedge")
        outcome = completed.get()
    failed_outcomes = {}
    while True:
        role, winner, result = outcome
        if result.error is not None and not isinstance(result.error, Exception):
            winner_event.set()
            cancel_hedge()
            raise result.error
        if on_completed is not None:
            on_completed(result)
        if winner:
            if role == "primary" and hedge_future is not None:
                cancel_hedge()
            return result
        if role == "primary":
            with winner_lock:
                if not winner_chosen and (hedge_future is None or cancel_hedge()):
                    winner_chosen = True
                    return result
        failed_outcomes[role] = result
        if len(failed_outcomes) == 2:
            return failed_outcomes["primary"]
        # The other attempt may still win; wait for its outcome and accounting.
        outcome = completed.get()
