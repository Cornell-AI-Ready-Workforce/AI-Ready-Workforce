"""Fail when a literal production event append bypasses the event registry."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from app.events.registry import EVENT_DEFINITIONS


ROOT = Path(__file__).resolve().parents[3]
APP_ROOT = ROOT / "apps" / "api" / "app"


@dataclass(frozen=True)
class EventSite:
    path: Path
    line: int
    event_type: str
    producer: str


def _literal_string(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _keyword_string(call: ast.Call, name: str) -> str | None:
    return next(
        (
            value
            for keyword in call.keywords
            if keyword.arg == name
            and (value := _literal_string(keyword.value)) is not None
        ),
        None,
    )


def _dict_event_types(call: ast.Call) -> set[str]:
    event_types: set[str] = set()
    for node in ast.walk(call):
        if not isinstance(node, ast.Dict):
            continue
        for key, value in zip(node.keys, node.values, strict=True):
            if _literal_string(key) != "event_type":
                continue
            event_type = _literal_string(value)
            if event_type is not None:
                event_types.add(event_type)
    return event_types


def _call_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def production_event_sites(app_root: Path = APP_ROOT) -> list[EventSite]:
    sites: list[EventSite] = []
    for path in sorted(app_root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
            call_name = _call_name(call)
            producer: str | None = None
            event_types: set[str] = set()
            if call_name in {"append_events", "build_stream_events"}:
                producer = _keyword_string(call, "producer")
                event_types = _dict_event_types(call)
            elif call_name == "_append_event" and len(call.args) >= 2:
                producer = _keyword_string(call, "producer") or "assistant"
                event_type = _literal_string(call.args[1])
                if event_type is not None:
                    event_types.add(event_type)
            elif call_name == "_event" and len(call.args) >= 2:
                producer = _keyword_string(call, "producer")
                event_type = _literal_string(call.args[1])
                if event_type is not None:
                    event_types.add(event_type)
            if producer is None:
                continue
            sites.extend(
                EventSite(
                    path=path.relative_to(ROOT),
                    line=call.lineno,
                    event_type=event_type,
                    producer=producer,
                )
                for event_type in sorted(event_types)
            )
    return sites


def event_registry_contract_violations(
    app_root: Path = APP_ROOT,
) -> list[str]:
    violations: list[str] = []
    for site in production_event_sites(app_root):
        definition = EVENT_DEFINITIONS.get(site.event_type)
        location = f"{site.path}:{site.line}"
        if definition is None:
            violations.append(
                f"{location}: unregistered event type {site.event_type!r}"
            )
            continue
        if site.producer not in definition.allowed_producers:
            violations.append(
                f"{location}: producer {site.producer!r} is not allowed for "
                f"event type {site.event_type!r}"
            )
    return violations


def main() -> int:
    violations = event_registry_contract_violations()
    if violations:
        print("Event registry contract violations:")
        for violation in violations:
            print(f"- {violation}")
        return 1
    print("Event registry contract check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
