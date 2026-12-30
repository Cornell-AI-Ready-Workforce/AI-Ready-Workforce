"""Codex decisions and a separate, plan-blind check of the workspace trace."""

import json
import os
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from aiw_scoring.engine_api import compile_unit, step_tiers
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from app.services.steps_wording import steps_wording
from scripts.persona_run.report import EFFORT, InvalidReview, Persona, validate_review


@dataclass(frozen=True)
class Task:
    number: int
    facts: dict
    questions: dict[str, str]
    tiers: dict[str, str]
    dimensions: dict[str, str]
    pins: dict[str, str]

    def planned(self, persona: Persona) -> dict[str, str]:
        return {key: self.questions[key] for key, tier in self.tiers.items() if persona.plans(tier)}


def tasks(unit: dict) -> list[Task]:
    files = unit["files"].copy()
    wording = json.loads(files.pop(unit["wording"])) if unit.get("wording") else None
    dimensions = unit.get("dimensions")
    resolved = compile_unit(files, unit["rubric"], unit["binding"], dimensions)
    questions = steps_wording(wording, library_questions=resolved.library_questions).questions
    steps = {
        key: (dimension, tier) for key, (dimension, tier) in step_tiers(resolved.rubric).items()
        if dimensions is None or dimension in dimensions
    }
    if not steps or any(tier not in {"easy", "medium", "hard"} for _, tier in steps.values()):
        raise ValueError("invalid_item_tiers")
    pins = {
        "rubric_sha256": resolved.rubric.sha256,
        "binding_sha256": resolved.binding_sha256,
        "facts_sha256": resolved.facts_sha256,
    }
    return [
        Task(number, resolved.facts[number], {key: questions[key] for key in steps},
             {key: tier for key, (_, tier) in steps.items()},
             {key: dimension for key, (dimension, _) in steps.items()}, pins)
        for number in sorted(resolved.facts)
    ]


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Message(Action):
    kind: Literal["message"]
    text: str | None = Field(default=None, min_length=1)
    option_id: str | None = Field(default=None, min_length=1)
    attachments: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def one_answer(self):
        if (self.text is None) == (self.option_id is None):
            raise ValueError("message_requires_text_or_option")
        return self


class Choose(Action):
    kind: Literal["choose"]
    slot: str = Field(min_length=1)
    artifact_id: str


class Open(Action):
    kind: Literal["open"]
    artifact_id: str


class Edit(Action):
    kind: Literal["edit"]
    artifact_id: str
    text: str
    element_id: str | None = None
    expected_text: str | None = None


class Reflection(Action):
    model_config = ConfigDict(str_strip_whitespace=True)

    did_well: str = Field(min_length=100, max_length=2500)
    improve_next: str = Field(min_length=100, max_length=2500)


class Submit(Action):
    kind: Literal["submit"]
    rating: int = Field(ge=1, le=5)
    reflection: Reflection | None = None


DECISION = TypeAdapter(Annotated[Message | Choose | Open | Edit | Submit, Field(discriminator="kind")])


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


def choice_slot(slots: list, action: Choose) -> dict:
    slot = next((slot for slot in slots if slot["key"] == action.slot), None)
    if slot is None:
        raise ActionError("deliverable_unknown")
    if action.artifact_id not in slot["eligible_artifact_ids"]:
        raise ActionError("deliverable_not_eligible")
    return slot


def selections(slots: list, choices: dict) -> list[tuple[dict, str]]:
    """Resolve the entire submission before making any automatic selection."""
    if not slots:
        raise ActionError("no_deliverables")
    selected_files = []
    for slot in slots:
        eligible = slot["eligible_artifact_ids"]
        if not eligible:
            raise ActionError("deliverable_missing")
        if len(eligible) == 1:
            selected = eligible[0]
        else:
            # Losing an alternative to another slot is safe. Gaining one needs a new choice.
            selected = slot.get("selected_artifact_id")
            choice = choices.get(slot["key"])
            if not choice or choice[0] != selected or selected not in eligible or set(eligible) - choice[1]:
                raise ActionError("deliverable_selection_ambiguous")
        selected_files.append((slot, selected))
    if len({key for _, key in selected_files}) != len(slots):
        raise ActionError("deliverable_duplicate")
    return selected_files


def validate_decision(reply, workspace: dict, opened: dict, choices: dict):
    action = DECISION.validate_python(reply)
    files = {file["artifact_id"]: file for file in workspace["files"]}
    if isinstance(action, Message):
        ids = action.attachments
        if len(ids) > 50:
            raise ActionError("attachment_limit")
        if len(ids) != len(set(ids)):
            raise ActionError("attachment_duplicate")
        if any(key not in files or files[key]["status"] != "source" for key in ids):
            raise ActionError("attachment_not_source")
        message_payload(action, {"items": workspace["conversation"]})
    elif isinstance(action, Choose):
        choice_slot(workspace["deliverables"], action)
    elif isinstance(action, Submit):
        if workspace["reflection_required"] and action.reflection is None:
            raise ActionError("reflection_missing")
        selections(workspace["deliverables"], choices)
    else:
        file = files.get(action.artifact_id)
        if file is None:
            raise ActionError("artifact_unknown")
        if isinstance(action, Edit):
            if file["read_only"] or file["status"] == "source":
                raise ActionError("read_only_artifact")
            if action.artifact_id not in opened:
                raise ActionError("edit_requires_open")
            if file["format"] in {"output_html_v1", "deck_html_v1"}:
                if not action.element_id or action.expected_text is None:
                    raise ActionError("missing_edit_target")
    return action


def invoke(model: str, instructions: str, inputs: dict) -> dict:
    with TemporaryDirectory() as folder:
        response = Path(folder) / "reply.json"
        # Keep stack credentials out of the CLI environment.
        env = {key: os.environ[key] for key in ("PATH", "HOME", "CODEX_HOME") if key in os.environ}
        subprocess.run(
            ["codex", "exec", "--ephemeral", "--ignore-user-config", "--no-subagents",
             "--skip-git-repo-check", "--sandbox", "read-only", "--model", model,
             "-c", f"model_reasoning_effort={json.dumps(EFFORT)}",
             "--output-last-message", str(response), "-"],
            cwd=folder, env=env, input=instructions + "\n" + json.dumps(inputs), text=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1800, check=True,
        )
        return json.loads(response.read_text())


class AuthorFileError(ValueError):
    """A receipt-safe reason that contains no authored text."""


def load_summaries(bundle: Path, digest: str, units: list[Task]) -> dict[str, str]:
    path = bundle.parent / "task-summary.json"
    try:
        summary = path.read_text().strip()
    except FileNotFoundError as exc:
        raise AuthorFileError(f"task_summary_missing at {path}") from exc
    if not summary or "PLACEHOLDER" in summary:
        raise AuthorFileError("author_text_required")
    try:
        data = json.loads(summary)
    except json.JSONDecodeError as exc:
        raise AuthorFileError("invalid_task_summary") from exc
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), dict):
        raise AuthorFileError("invalid_task_summary")
    summaries = data["tasks"]
    if data.get("bundle_digest") != digest or set(summaries) != {str(task.number) for task in units}:
        raise AuthorFileError("summary_bundle_mismatch")
    if not all(isinstance(text, str) and text.strip() for text in summaries.values()):
        raise AuthorFileError("empty_task_summary")
    return summaries


@dataclass(frozen=True)
class Player:
    model: str
    prompt: str
    review_prompt: str
    summaries: dict[str, str]

    @classmethod
    def load(cls, model: str, digest: str, units: list[Task], bundle: Path) -> Player:
        summaries = load_summaries(bundle, digest, units)
        folder = Path(__file__).parent
        prompt, review = [(folder / name).read_text().strip() for name in ("persona.txt", "review.txt")]
        if any(not text or "PLACEHOLDER" in text for text in (prompt, review)):
            raise AuthorFileError("author_text_required")
        return cls(model, prompt, review, summaries)

    def _reply(self, prompt: str, inputs: dict, validate):
        for attempt in range(2):
            try:
                return validate(invoke(self.model, prompt, inputs))
            except (json.JSONDecodeError, ValidationError, InvalidReview, ActionError) as exc:
                if attempt:
                    raise
                if "workspace" in inputs:
                    code = str(exc) if isinstance(exc, ActionError) else "invalid_action"
                    inputs = {**inputs, "refused": code}

    def decide(self, task: Task, persona: Persona, workspace: dict, opened: dict, choices: dict):
        planned = task.planned(persona)
        inputs = {
            "persona": asdict(persona), "task": task.number, "summary": self.summaries[str(task.number)],
            "planned": planned,
            "unplanned": {key: question for key, question in task.questions.items() if key not in planned},
            "workspace": workspace,
        }
        return self._reply(self.prompt, inputs, lambda reply: validate_decision(reply, workspace, opened, choices))

    def review(self, task: Task, trace: list, files: list) -> dict:
        inputs = {
            "task": task.number, "facts": task.facts, "questions": task.questions, "trace": trace,
            "files": [{key: file[key] for key in ("artifact_id", "title", "status")} for file in files],
        }
        return self._reply(self.review_prompt, inputs, lambda reply: validate_review(reply, task.questions))
