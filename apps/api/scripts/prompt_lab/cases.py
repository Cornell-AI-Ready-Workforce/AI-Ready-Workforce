from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator
import yaml

from .errors import LabError

Agent = Literal["assistant"]


class Assertion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1)
    op: Literal["eq", "in", "contains", "not_contains", "exists"]
    value: Any = None

    @model_validator(mode="after")
    def explicit_value(self):
        if self.op != "exists" and "value" not in self.model_fields_set:
            raise ValueError("assertion_value_required")
        return self


class Expectation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assertions: list[Assertion] = Field(default_factory=list)
    checklist: list[str] = Field(default_factory=list)
    judgment: Literal["good", "bad", "unreviewed"] = "unreviewed"


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,119}$")
    agent: Agent
    origin: Literal["real", "hand_written"]
    input: dict[str, Any]
    pack: str | None = None
    expect: Expectation = Field(default_factory=Expectation)
    notes: str = ""

    @model_validator(mode="after")
    def source_fields(self):
        if not isinstance(self.input.get("export", self.input.get("path")), str):
            raise ValueError("input_path_required")
        checksum = self.input.get("sha256")
        if checksum is not None and (not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum)):
            raise ValueError("input_checksum_invalid")
        return self


def load_cases(path: Path) -> list[Case]:
    try:
        cases = TypeAdapter(list[Case]).validate_python(yaml.safe_load(path.read_text()))
    except OSError, yaml.YAMLError, ValidationError:
        raise LabError("case_validation_error") from None
    if not cases:
        raise LabError("empty_case_set")
    if len({case.id for case in cases}) != len(cases):
        raise LabError("duplicate_case_id")
    return cases


def content_hash(path: Path) -> str:
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    if path.is_dir():
        entries = [
            (str(file.relative_to(path)), content_hash(file)) for file in sorted(path.rglob("*")) if file.is_file()
        ]
        return hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode()).hexdigest()
    raise LabError("input_missing", status="unavailable")


def resolve_input(case: Case) -> Path:
    path = Path(case.input.get("export", case.input.get("path"))).expanduser()
    if not path.is_absolute():
        root = os.getenv("AIW_PROMPT_LAB_INPUT_ROOT", "").strip()
        if not root:
            raise LabError("input_root_missing", detail="Set AIW_PROMPT_LAB_INPUT_ROOT for relative case inputs.")
        path = Path(root).expanduser() / path
    path = path.resolve()
    actual = content_hash(path)
    if case.input.get("sha256") and case.input["sha256"] != actual:
        raise LabError("input_checksum_mismatch", status="unavailable")
    return path


def input_hash(case: Case) -> str:
    source = resolve_input(case)
    identity = {"source": content_hash(source), "input": case.input, "agent": case.agent}
    index = source.parent / "blind" / "index.csv"
    if source.is_file() and index.is_file():
        identity["selector"] = content_hash(index)
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def check_assertions(output: dict, assertions) -> list[dict]:
    checks = []
    missing = object()
    for item in assertions:
        rule = item if isinstance(item, Assertion) else Assertion.model_validate(item)
        current = output
        for part in rule.path.split("."):
            try:
                current = current[int(part)] if isinstance(current, list) and part.isdecimal() else current[part]
            except KeyError, IndexError, TypeError:
                current = missing
                break
        met, detail = False, None
        if current is missing:
            detail = "path_missing"
        else:
            try:
                if rule.op == "exists":
                    met = True
                elif rule.op == "eq":
                    met = current == rule.value
                elif rule.op == "in":
                    met = current in rule.value
                elif rule.op == "contains":
                    met = rule.value in current
                else:
                    met = rule.value not in current
            except TypeError:
                detail = "incompatible_value"
        checks.append({**rule.model_dump(), "met": bool(met), "detail": detail})
    return checks
