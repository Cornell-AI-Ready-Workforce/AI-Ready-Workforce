from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

from app.core.config import get_settings

ROOT_DIR = Path(__file__).resolve().parents[4]


class RuntimeProfileError(ValueError):
    pass


class RuntimeResourceLimits(BaseModel):
    cpus: str
    memory: str
    pids: int = Field(gt=0)
    timeout_seconds: int = Field(gt=0)
    tmpfs: str


class RuntimeProfile(BaseModel):
    profile_id: str
    display_name: str
    image: str
    network_egress: Literal["deny_by_default"]
    resource_limits: RuntimeResourceLimits
    python_packages: list[str] = Field(default_factory=list)
    cli_tools: list[str] = Field(default_factory=list)
    smoke_imports: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_profile_contract(self) -> "RuntimeProfile":
        if not self.python_packages:
            raise ValueError("runtime_profile_python_packages_required")
        if not self.cli_tools:
            raise ValueError("runtime_profile_cli_tools_required")
        if not self.smoke_imports:
            raise ValueError("runtime_profile_smoke_imports_required")
        if len(set(self.python_packages)) != len(self.python_packages):
            raise ValueError("runtime_profile_duplicate_python_package")
        if len(set(self.cli_tools)) != len(self.cli_tools):
            raise ValueError("runtime_profile_duplicate_cli_tool")
        if len(set(self.smoke_imports)) != len(self.smoke_imports):
            raise ValueError("runtime_profile_duplicate_smoke_import")
        return self


def _profiles_dir() -> Path:
    raw = get_settings().session_runtime_profiles_dir.strip()
    path = Path(raw)
    return path if path.is_absolute() else ROOT_DIR / path


def load_runtime_profile(profile_id: str | None = None) -> RuntimeProfile:
    resolved_profile_id = (profile_id or get_settings().session_executor_runtime_profile).strip()
    if not resolved_profile_id:
        raise RuntimeProfileError("runtime_profile_id_required")
    if "/" in resolved_profile_id or "\\" in resolved_profile_id:
        raise RuntimeProfileError("runtime_profile_id_invalid")

    profile_path = _profiles_dir() / f"{resolved_profile_id}.json"
    if not profile_path.exists():
        raise RuntimeProfileError(f"runtime_profile_not_found:{resolved_profile_id}")
    try:
        payload = json.loads(profile_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeProfileError(f"runtime_profile_invalid_json:{resolved_profile_id}") from exc
    try:
        profile = RuntimeProfile.model_validate(payload)
    except ValidationError as exc:
        first_error = exc.errors()[0] if exc.errors() else {}
        message = first_error.get("msg")
        if isinstance(message, str) and "Value error," in message:
            message = message.split("Value error,", 1)[1].strip()
        raise RuntimeProfileError(str(message or f"runtime_profile_invalid:{resolved_profile_id}")) from exc
    if profile.profile_id != resolved_profile_id:
        raise RuntimeProfileError(f"runtime_profile_id_mismatch:{resolved_profile_id}")
    return profile


def runtime_profile_summary(profile: RuntimeProfile) -> dict:
    return {
        "profile_id": profile.profile_id,
        "display_name": profile.display_name,
        "network_egress": profile.network_egress,
        "python_packages": list(profile.python_packages),
        "cli_tools": list(profile.cli_tools),
        "resource_limits": profile.resource_limits.model_dump(mode="json"),
    }
