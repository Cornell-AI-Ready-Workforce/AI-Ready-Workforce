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
    questions = steps_wording(wording).questions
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
    did_well: str = Field(min_length=100, max_length=2500)
    improve_next: str = Field(min_length=100, max_length=2500)


class Submit(Action):
    kind: Literal["submit"]
    rating: int = Field(ge=1, le=5)
    reflection: Reflection | None = None


DECISION = TypeAdapter(Annotated[Message | Choose | Open | Edit | Submit, Field(discriminator="kind")])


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


@dataclass(frozen=True)
class Player:
    model: str
    prompt: str
    review_prompt: str
    summaries: dict[str, str]

    @classmethod
    def load(cls, model: str, digest: str, units: list[Task]) -> Player:
        folder = Path(__file__).parent
        prompt, review, summary = [
            (folder / name).read_text().strip() for name in ("persona.txt", "review.txt", "task-summary.json")
        ]
        if any(not text or "PLACEHOLDER" in text for text in (prompt, review, summary)):
            raise ValueError("author_text_required")
        data = json.loads(summary)
        if data["bundle_digest"] != digest or set(data["tasks"]) != {str(task.number) for task in units}:
            raise ValueError("summary_bundle_mismatch")
        if not all(isinstance(text, str) and text.strip() for text in data["tasks"].values()):
            raise ValueError("empty_task_summary")
        return cls(model, prompt, review, data["tasks"])

    def _reply(self, prompt: str, inputs: dict, validate):
        for attempt in range(2):
            try:
                return validate(invoke(self.model, prompt, inputs))
            except (json.JSONDecodeError, ValidationError, InvalidReview):
                if attempt:
                    raise

    def decide(self, task: Task, persona: Persona, workspace: dict):
        inputs = {
            "persona": asdict(persona), "task": task.number, "summary": self.summaries[str(task.number)],
            "planned": task.planned(persona), "workspace": workspace,
        }
        return self._reply(self.prompt, inputs, DECISION.validate_python)

    def review(self, task: Task, trace: list) -> dict:
        inputs = {
            "task": task.number, "facts": task.facts, "questions": task.questions, "trace": trace,
        }
        return self._reply(self.review_prompt, inputs, lambda reply: validate_review(reply, task.questions))
