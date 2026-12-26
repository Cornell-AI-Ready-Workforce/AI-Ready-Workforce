"""Run one synthetic participant on an already running local API and worker."""

from __future__ import annotations

import time
from html import escape
from urllib.parse import parse_qs, quote, urlsplit
from uuid import UUID, uuid4

import httpx

from scripts.persona_run.player import Choose, Edit, Message, Open, Player, Submit, Task
from scripts.persona_run.report import Persona
from scripts.scale_artifacts import revision_payload
from scripts.scale_post_submit import debrief_state


def launch_token(url: str) -> str:
    parsed = urlsplit(url)
    tokens = parse_qs(parsed.query).get("token", [])
    if parsed.path != "/assessment/start" or len(tokens) != 1 or not 8 <= len(tokens[0]) <= 256:
        raise ValueError("invalid launch URL")
    return tokens[0]


def terminal_turn(conversation: dict, message_id: str) -> str | None:
    active = conversation.get("active_turn")
    if active and active.get("request_message_id") == message_id:
        return None
    for item in reversed(conversation["items"]):
        if item["kind"] == "message":
            message = item["message"]
            if message["role"] == "assistant" and message.get("metadata", {}).get("request_message_id") == message_id:
                return "settled"
        elif item.get("request_message_id") == message_id:
            if item["kind"] == "assistant_failure":
                return "failed"
            if item["kind"] == "assistant_turn":
                return "settled" if item["outcome"] == "completed" else "failed"
            if item["kind"] == "change_set":
                return "settled"
    return None


class ActionError(ValueError):
    """A fixed driver code safe to include in a failed receipt."""


def message_payload(action: Message, conversation: dict) -> dict:
    body = {"body": action.text, "attached_artifact_ids": action.attachments}
    answered = set()
    for item in reversed(conversation["items"]):
        if item["kind"] != "message":
            continue
        message = item["message"]
        metadata = message["metadata"]
        if metadata.get("interaction_type") == "question_answer":
            answered.add(metadata["question_message_id"])
        if metadata.get("interaction_type") == "question" and message["message_id"] not in answered:
            question = metadata["question"]
            if action.option_id is not None:
                labels = {option["id"]: option["label"] for option in question["options"]}
                if action.option_id not in labels:
                    raise ActionError("question_option_unknown")
                body["body"] = labels[action.option_id]
            elif not question["allow_free_text"]:
                raise ActionError("question_option_required")
            body["metadata"] = {
                "interaction_type": "question_answer", "question_message_id": message["message_id"],
                "selected_option_id": action.option_id, "free_text": action.text,
            }
            return body
    if action.option_id is not None:
        raise ActionError("question_missing")
    return body


def edit_payload(artifact: dict, edit: Edit) -> dict:
    if artifact["read_only"] or artifact["status"] == "source":
        raise ValueError("read_only_artifact")
    if artifact["format"] not in {"output_html_v1", "deck_html_v1"}:
        return revision_payload(artifact, content=edit.text)
    if not edit.element_id or edit.expected_text is None:
        raise ValueError("missing_edit_target")
    payload = {
        "base_revision_id": artifact["latest_revision"]["revision_id"], "client_save_id": str(uuid4()),
        "ops": [{"kind": "set_text", "id": edit.element_id, "expected_text": edit.expected_text,
                 "html": escape(edit.text)}],
    }
    if artifact["format"] == "output_html_v1":
        payload["schema_version"] = "output_transaction_v1"
    return payload


class Driver:
    def __init__(self, client: httpx.Client):
        self.client = client
        self.step = "launch"
        self.task = None
        self.headers = {}
        self.choices = {}

    def request(self, step, method, path, payload=None):
        self.step = step
        response = self.client.request(method, path, headers=self.headers, json=payload)
        response.raise_for_status()
        return response.json() if response.content else {}

    def poll(self, step, path, settled, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            body = self.request(step, "GET", path)
            if settled(body):
                return body
            time.sleep(1)
        raise TimeoutError(step)

    def launch(self, url: str, expected: str | None) -> str:
        self.headers = {}
        self.choices.clear()
        launch = self.request("launch", "POST", "/v1/assessment-launch", {"token": launch_token(url)})
        sid = str(UUID(launch["session_id"]))
        if expected is not None and sid != expected:
            raise ValueError("session_mismatch")
        self.root = f"/v1/sessions/{sid}"
        self.workspace = self.root + "/workspace"
        self.assessment = f"/v1/assessment-sessions/{sid}"
        self.headers = {"Authorization": "Bearer " + launch["access_token"]}
        session = self.request("entry", "GET", self.root)
        if session["id"] != sid or session["status"] not in {"created", "active"}:
            raise ValueError("session_not_active")
        policy = session["policy"]
        if policy["feedback_condition"] != "ai_feedback_chat":
            raise ValueError("feedback_condition_mismatch")
        if not policy["preflight_acknowledged"]:
            self.request("acknowledge", "POST", self.root + "/events", {"events": [
                {"event_type": "candidate_preflight_acknowledged", "payload": {
                    "acknowledged_items": ["task_expectations", "ai_policy", "feedback_visibility"],
                    "surface": "cowork_workspace"}},
                {"event_type": "preflight_completed", "payload": {"source": "entry_launch"}},
            ]})
        if policy.get("attempt_role") != "final_memo":
            self.request("tour_skip", "POST", self.root + "/events", {"events": [
                {"event_type": "cowork_tour_terminated", "payload": {"reason": "skipped"}},
            ]})
        return sid

    def turn(self, action: Message, conversation: dict) -> dict:
        sent = self.request("message", "POST", self.workspace + "/messages", message_payload(action, conversation))
        mid = str(UUID(sent["message_id"]))
        self.request("assistant_turn", "POST", self.workspace + "/assistant/turn", {"request_message_id": mid})
        conversation = self.poll("turn_poll", self.workspace + "/conversation",
                                 lambda body: terminal_turn(body, mid), 900)
        if terminal_turn(conversation, mid) != "settled":
            raise RuntimeError("assistant_turn_failed")
        return conversation

    def choose(self, slot: dict, artifact_id: str) -> None:
        if artifact_id not in slot["eligible_artifact_ids"]:
            raise ActionError("deliverable_not_eligible")
        key = slot["key"]
        if artifact_id != slot.get("selected_artifact_id"):
            path = self.workspace + "/deliverables/" + quote(key, safe="") + "/selection"
            self.request("select", "PUT", path, {"artifact_id": str(UUID(artifact_id))})
        self.choices[key] = (artifact_id, set(slot["eligible_artifact_ids"]))

    def play(self, player: Player, task: Task, persona: Persona, more: bool) -> tuple[Submit, list]:
        conversation = self.request("conversation", "GET", self.workspace + "/conversation")
        opened = {}
        trace = []
        for _ in range(50):
            files = self.request("artifacts", "GET", self.workspace + "/artifacts")["items"]
            inventory = [{key: file[key] for key in ("artifact_id", "title", "status", "format", "read_only")}
                         for file in files]
            slots = self.request("progress", "GET", self.workspace + "/progress")["deliverables"]
            self.step = "player"
            action = player.decide(task, persona, {
                "files": inventory, "conversation": conversation["items"], "actions": trace,
                "reflection_required": more, "deliverables": slots,
            })
            if isinstance(action, Submit):
                if more and action.reflection is None:
                    raise ActionError("reflection_missing")
                return action, [*trace, {"conversation": conversation["items"]}]
            event = action.model_dump()
            if isinstance(action, Message):
                conversation = self.turn(action, conversation)
                # A turn may have replaced any of the revisions the candidate saw.
                opened.clear()
            elif isinstance(action, Choose):
                slot = next((slot for slot in slots if slot["key"] == action.slot), None)
                if slot is None:
                    raise ActionError("deliverable_unknown")
                self.choose(slot, action.artifact_id)
            else:
                artifact_id = str(UUID(action.artifact_id))
                path = self.workspace + "/artifacts/" + artifact_id
                if isinstance(action, Open):
                    artifact = self.request("open", "GET", path + "?open_trigger=candidate")
                else:
                    self.step = "edit"
                    if artifact_id not in opened:
                        raise ActionError("edit_requires_open")
                    payload = edit_payload(opened[artifact_id], action)
                    artifact = self.request("save", "POST", path + "/revisions", payload)["artifact"]
                if artifact["artifact_id"] != artifact_id:
                    raise ValueError("artifact_mismatch")
                opened[artifact_id] = artifact
                event.update(title=artifact["title"], content=artifact["latest_revision"]["content"])
            trace.append(event)
        raise RuntimeError("action_limit")

    def submit(self, decision: Submit) -> dict:
        slots = self.request("deliverables", "GET", self.workspace + "/progress")["deliverables"]
        if not slots:
            raise ActionError("no_deliverables")
        for slot in slots:
            eligible = slot["eligible_artifact_ids"]
            selected = slot.get("selected_artifact_id")
            if not eligible:
                raise ActionError("deliverable_missing")
            if len(eligible) == 1:
                self.choose(slot, eligible[0])
            else:
                # Choosing a file for another slot can remove an alternative here. A new
                # alternative, unlike a removed one, requires a fresh decision.
                choice = self.choices.get(slot["key"])
                if not choice or choice[0] != selected or selected not in eligible or set(eligible) - choice[1]:
                    raise ActionError("deliverable_selection_ambiguous")
        if self.request("preflight", "GET", self.root + "/score-preflight")["status"] != "ready":
            raise ValueError("submit_not_ready")
        job = self.request("submit", "POST", self.root + "/submit", {})
        job_id = str(UUID(job["score_job_id"]))
        rating = self.assessment + "/self-assessment"
        if self.request("self_assessment", "GET", rating)["required"]:
            self.request("rate", "POST", rating, {"rating": decision.rating})

        def completed(body):
            if body["job_id"] != job_id or body["status"].startswith("failed") or body["status"] == "cancelled":
                raise RuntimeError("score_job_failed")
            return body["status"] == "completed"

        self.poll("score", self.root + "/scoring-job", completed, 1800)
        feedback = self.request("debrief", "GET", self.assessment + "/debrief")
        if debrief_state(feedback) != "ready":
            raise RuntimeError("feedback_failed")
        if feedback.get("feedback_instance_id"):
            path = self.root + "/feedback-instance/" + str(UUID(feedback["feedback_instance_id"])) + "/displayed"
            self.request("displayed", "POST", path, {"outcome": "displayed"})
        return feedback

    def chat(self) -> list:
        path = self.root + "/feedback-chat"
        chat = self.request("chat_open", "GET", path)
        exchange = self.request("chat_send", "POST", path + "/messages", {"text": chat["suggestion_chips"][0]})
        reply_id = exchange["reply"]["id"]

        def delivered(body):
            for message in body["messages"]:
                if message["id"] == reply_id:
                    if message["status"] == "failed":
                        raise RuntimeError("chat_failed")
                    return message["status"] == "delivered"
            return False

        body = self.poll("chat_reply", path, delivered, 900)
        return [{"role": message["role"], "text": message["text"]} for message in body["messages"]]

    def finish(self, decision: Submit, more: bool):
        if more:
            self.step = "reflection"
            if decision.reflection is None:
                raise ValueError("reflection_missing")
            self.request("reflection", "POST", self.assessment + "/self-reflection", decision.reflection.model_dump())
        self.request("reaction", "POST", self.assessment + "/feedback-reaction", {"usefulness": "moderately"})

    def session(self, seed: dict, player: Player, persona: Persona, tasks: list[Task]) -> list:
        url, expected = seed["url"], seed["session_id"]
        results = []
        for task in tasks:
            self.task = task.number
            sid = self.launch(url, expected)
            more = task.number < len(tasks)
            decision, trace = self.play(player, task, persona, more)
            feedback = self.submit(decision)
            if (feedback["session_id"] != sid or feedback["run_id"] != seed["run_id"]
                    or bool(feedback.get("next_attempt_start_url")) != more
                    or results and feedback["source_session_id"] != results[-1]["session_id"]):
                raise ValueError("debrief_mismatch")
            chat = self.chat() if task.number == 1 else []
            self.finish(decision, more)
            self.step = "review"
            observed = player.review(task, trace)
            results.append({
                "session_id": sid, "observed": observed, "cards": feedback["fluency_sections"], "chat": chat,
            })
            if more:
                url, expected = feedback["next_attempt_start_url"], feedback.get("next_attempt_session_id")
        return results
