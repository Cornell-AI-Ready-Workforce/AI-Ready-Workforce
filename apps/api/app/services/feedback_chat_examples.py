"""One decision for the single optional example in a feedback chat reply."""
from dataclasses import dataclass
import logging
from time import perf_counter

from app.services.feedback_assistant import validate_and_repair_tips
from app.services.feedback_prose import replace_source_titles

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExampleOutcome:
    first: str = "none"
    repair: bool = False
    result: str = "none"
    elapsed_ms: int = 0

    def log(self, reply_status: str) -> None:
        # No call IDs, step names, reasons, evidence, or text. Only count committed replies.
        logger.info("feedback_chat_example_outcome reply=%s first=%s repair=%d result=%s ms=%d",
                    reply_status, self.first, self.repair, self.result, self.elapsed_ms)


def check_example(original, bundle, provider, context, replacement_counts):
    """Report the first decision, even if a second check or rewrite later succeeds."""
    start = perf_counter()
    traces = []
    first_checks = {}
    tip = None
    first = "interrupted"
    result = "unavailable"
    try:
        tips, ledger = validate_and_repair_tips([original], bundle, provider, context, traces, first_checks=first_checks)
    except Exception as error:
        # L140: a failure in the example path still delivers the independent answer.
        logger.warning("feedback_chat_example_failed error_type=%s", type(error).__name__)
    else:
        entry, = ledger
        if tips:
            tip, = tips
            for name in ("message", "action"):
                value = getattr(tip, name)
                if value is not None:
                    setattr(tip, name, replace_source_titles(value, bundle["sources"], counts=replacement_counts))
            result = "original"
            if entry["status"] == "repaired":
                before = replace_source_titles(original.message or original.action, bundle["sources"])
                result = "unchanged" if before == (tip.message or tip.action) else "replacement"
        elif entry["final_failures"] not in (["check_reference"], ["check_unavailable"], ["repair_unavailable"]):
            result = "withheld"
    if first_checks:
        errors = first_checks[original.move_id]
        if not traces or traces[0].purpose != "feedback_assistant_tip_check":
            first = "local"
        elif errors in (["check_reference"], ["check_unavailable"]):
            first = "invalid"
        else:
            first = "rejected" if errors else "accepted"
    repair = any(trace.purpose == "feedback_assistant_tip_repair" for trace in traces)
    return tip, ExampleOutcome(first, repair, result, round((perf_counter() - start) * 1000))
