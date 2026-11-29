from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Literal, Protocol

from ..cases import Case


@dataclass
class ArmContext:
    """Inputs supplied to each adapter invocation.

    arm: ``production`` or ``proposed``; identifies the comparison arm.
    tree: Absolute checkout path whose ``app`` modules the worker loaded.
    runtime: JSON runtime manifest, with per-agent routes under ``agents``.
    provider_factory: Callable accepting ``kind`` (``evaluator`` or ``assistant``)
        and optional ``agent`` to select another lab agent's runtime route.
        It returns a production provider with call recording. Tenant and other
        provider kwargs may be passed; runtime routing stays manifest-owned.
        The factory exposes ``calls`` and ``prompts`` for private result capture.
    frozen_dir: Private run directory holding production frozen JSON files.
    scratch_database_url: Scratch database URL for assistant replay; None here.
    dry_run: Render prompts using production smoke responses, with no transport.
    """

    arm: Literal["production", "proposed"]
    tree: Path
    runtime: dict
    provider_factory: Callable
    frozen_dir: Path
    scratch_database_url: str | None = None
    dry_run: bool = False


@dataclass
class Output:
    output: dict = field(default_factory=dict)
    display: list[dict] = field(default_factory=list)
    status: Literal["ok", "failed", "unavailable", "harness_error"] = "ok"
    failure_code: str | None = None


class Adapter(Protocol):
    agent: str

    def freeze(self, case: Case, ctx: ArmContext) -> dict: ...

    def run(self, case: Case, frozen: dict, ctx: ArmContext) -> Output: ...
