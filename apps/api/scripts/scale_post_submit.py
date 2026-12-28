"""The load driver's steps_v1 feedback, chat and Task 2 handoff."""

import asyncio
import time
from urllib.parse import parse_qs, urlsplit


class DebriefReadFailure:
    """A terminal read result containing only a fixed, safe lifecycle code."""

    def __init__(self, body=None):
        self.code = "debrief_read_failed"
        if isinstance(body, dict):
            for field in ("detail", "error_detail", "error_code"):
                value = body.get(field)
                code = value.partition(":")[0] if isinstance(value, str) else None
                if code in {"feedback_withheld", "scoring_protocol_retired"}:
                    self.code = code
                    break


def debrief_state(feedback):
    """A successful debrief GET is ready, as in actions/assessment-runs.ts:235-237.

    The bench additionally refuses failed cards (B14); the client can display their error card.
    Unknown shapes fail rather than entering a retired summary phase.
    """
    if not isinstance(feedback, dict) or feedback.get("scoring_protocol") != "steps_v1":
        return "debrief_shape_unknown"
    if feedback.get("feedback_condition") not in ("ai_feedback", "ai_feedback_chat"):
        return "debrief_shape_unknown"
    check = feedback.get("card_check")
    if not isinstance(check, dict) or check.get("status") not in ("ok", "rewritten", "failed"):
        return "debrief_shape_unknown"
    return "feedback_failed" if check["status"] == "failed" else "ready"


async def post_submit(origin, root, headers, participant, *, request, lifecycle_failures,
                      score_deadline_seconds, post_poll_seconds, chat_poll_seconds):
    from scripts.seed_qa_session import SYNTHETIC_QA_BODY
    assessment = origin + f"/v1/assessment-sessions/{participant['session_id']}"
    if await request("POST", root + "/submit", "submit", headers, json={}) is None:
        return False
    if await request("POST", assessment + "/self-assessment", "self_assessment_post", headers,
                     expected=201, json={"rating": 3}) is None:
        return False
    score_deadline = time.monotonic() + score_deadline_seconds
    while time.monotonic() < score_deadline:
        began = time.monotonic()
        feedback, job, _rating = await asyncio.gather(
            request("GET", assessment + "/debrief", "debrief", headers, conditional=True, waiting=True),
            request("GET", root + "/scoring-job", "scoring_job", headers, conditional=True),
            request("GET", assessment + "/self-assessment", "self_assessment_get", headers, conditional=True),
        )
        if job and job["status"].startswith("failed"):
            lifecycle_failures["score_failed"] += 1
            return False
        if isinstance(feedback, DebriefReadFailure):
            lifecycle_failures[feedback.code] += 1
            return False
        if feedback is not None:
            state = debrief_state(feedback)
            if state != "ready":
                lifecycle_failures[state] += 1
                return False
            break
        await asyncio.sleep(max(0, min(score_deadline, began + post_poll_seconds) - time.monotonic()))
    else:
        lifecycle_failures["score_deadline"] += 1
        return False
    if feedback["feedback_condition"] == "ai_feedback_chat":
        chat_root = root + "/feedback-chat"
        chat = await request("GET", chat_root, "feedback_chat", headers, conditional=True)
        if not chat or not chat.get("available") or not chat.get("suggestion_chips"):
            lifecycle_failures["feedback_chat_unavailable"] += 1
            return False
        exchange = await request("POST", chat_root + "/messages", "feedback_chat_post", headers,
                                 expected=202, json={"text": chat["suggestion_chips"][0]})
        if exchange is None:
            return False
        reply_id = exchange["reply"]["id"]
        chat_deadline = time.monotonic() + score_deadline_seconds
        while time.monotonic() < chat_deadline:
            began = time.monotonic()
            chat = await request("GET", chat_root, "feedback_chat", headers, conditional=True)
            reply = next((m for m in chat["messages"] if m["id"] == reply_id), None) if chat else None
            if reply and reply["status"] == "delivered":
                break
            if reply and reply["status"] == "failed":
                lifecycle_failures["feedback_chat_failed"] += 1
                return False
            await asyncio.sleep(max(0, min(chat_deadline, began + chat_poll_seconds) - time.monotonic()))
        else:
            lifecycle_failures["feedback_chat_deadline"] += 1
            return False
    reflection = " ".join([SYNTHETIC_QA_BODY] * 2)
    if await request("POST", assessment + "/self-reflection", "self_reflection", headers,
                     expected=201, json={"did_well": reflection, "improve_next": reflection}) is None:
        return False
    if await request("POST", assessment + "/feedback-reaction", "feedback_reaction", headers,
                     expected=201, json={"usefulness": "very"}) is None:
        return False
    token = parse_qs(urlsplit(feedback["next_attempt_start_url"]).query)["token"][0]
    task2 = await request("POST", origin + "/v1/assessment-launch", "task_2_launch", {},
                          expected=201, json={"token": token})
    if task2 is None or task2["session_id"] == participant["session_id"]:
        lifecycle_failures["task_2_not_launched"] += 1
        return False
    # The driver stops at handoff. Keep early arrivals from timing out while later jobs finish.
    clock = await request("POST", origin + f"/v1/sessions/{task2['session_id']}/timebox/pause",
                          "task_2_pause", {"Authorization": f"Bearer {task2['access_token']}"})
    if not clock or clock.get("timebox_state") != "paused":
        lifecycle_failures["task_2_not_paused"] += 1
        return False
    return True
