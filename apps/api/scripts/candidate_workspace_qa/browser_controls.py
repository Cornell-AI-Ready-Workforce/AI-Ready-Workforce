from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from app.sim.browser import BrowserSession
from scripts.candidate_workspace_qa.common import (
    REMOVED_INLINE_WORKSPACE_COPY,
)


def _assert_snapshot_contains(snapshot: Any, expected_texts: list[str], *, step: str) -> None:
    screen = str(getattr(snapshot, "screen", ""))
    for text in expected_texts:
        if text not in screen:
            raise RuntimeError(f"{step} missing rendered text: {text}")


def _wait_for_snapshot(browser: BrowserSession, texts: list[str], *, step: str, timeout_seconds: float = 12.0):
    deadline = time.monotonic() + timeout_seconds
    last_snapshot = None
    while time.monotonic() < deadline:
        last_snapshot = browser.snapshot()
        if all(text in last_snapshot.screen for text in texts):
            return last_snapshot
        time.sleep(0.5)
    if last_snapshot is not None:
        _assert_snapshot_contains(last_snapshot, texts, step=step)
    raise RuntimeError(f"{step} did not produce a browser snapshot")


def _click(browser: BrowserSession, snapshot: Any, label: str):
    label_lower = label.lower()
    for control in getattr(snapshot, "controls", ()):
        if label_lower in control.name.lower() and not control.disabled:
            _, next_snapshot = browser.act(["click", control.ref])
            return next_snapshot
    raise RuntimeError(f"click target not found: {label}")


def _enabled_control_exact(
    snapshot: Any,
    *,
    name: str,
    role: str,
    step: str,
) -> Any:
    matches = [
        control
        for control in getattr(snapshot, "controls", ())
        if control.name == name
        and control.role == role
        and not control.disabled
    ]
    if len(matches) != 1:
        raise RuntimeError(
            f"{step} expected one enabled {role} named {name!r}; "
            f"found {len(matches)}"
        )
    return matches[0]


def _click_exact(
    browser: BrowserSession,
    snapshot: Any,
    *,
    name: str,
    role: str = "button",
    step: str,
):
    control = _enabled_control_exact(
        snapshot,
        name=name,
        role=role,
        step=step,
    )
    _, next_snapshot = browser.act(["click", control.ref])
    return next_snapshot


def _click_last_exact(
    browser: BrowserSession,
    snapshot: Any,
    *,
    name: str,
    role: str = "button",
    step: str,
):
    matches = [
        control
        for control in getattr(snapshot, "controls", ())
        if control.name == name
        and control.role == role
        and not control.disabled
    ]
    if not matches:
        raise RuntimeError(
            f"{step} expected at least one enabled {role} named {name!r}"
        )
    _, next_snapshot = browser.act(["click", matches[-1].ref])
    return next_snapshot


def _fill_exact(
    browser: BrowserSession,
    snapshot: Any,
    *,
    name: str,
    text: str,
    step: str,
):
    control = _enabled_control_exact(
        snapshot,
        name=name,
        role="textbox",
        step=step,
    )
    _, next_snapshot = browser.act(["fill", control.ref, text])
    return next_snapshot


def _wait_for_control(
    browser: BrowserSession,
    *,
    name: str,
    role: str,
    step: str,
    timeout_seconds: float = 20.0,
):
    deadline = time.monotonic() + timeout_seconds
    last_snapshot = None
    while time.monotonic() < deadline:
        last_snapshot = browser.snapshot()
        try:
            _enabled_control_exact(
                last_snapshot,
                name=name,
                role=role,
                step=step,
            )
        except RuntimeError:
            time.sleep(0.5)
            continue
        return last_snapshot
    screen = str(getattr(last_snapshot, "screen", ""))
    raise RuntimeError(
        f"{step} did not expose one enabled {role} named {name!r}; "
        f"last screen={screen[:500]!r}"
    )


def _snapshot_has_composer(snapshot: Any) -> bool:
    return any(
        getattr(control, "role", "") == "textbox"
        and getattr(control, "name", "") == "Ask the AI Assistant"
        for control in getattr(snapshot, "controls", ())
    )


def _single_composer_only(snapshot: Any) -> bool:
    controls = tuple(getattr(snapshot, "controls", ()))
    ask_composers = [
        control
        for control in controls
        if getattr(control, "role", "") == "textbox"
        and getattr(control, "name", "") == "Ask the AI Assistant"
        and not getattr(control, "disabled", False)
    ]
    legacy_names = {"Request change", "Request a change", "Composer mode"}
    return len(ask_composers) == 1 and all(
        getattr(control, "name", "") not in legacy_names
        for control in controls
    )


def _time_remaining_visible(screen: str) -> bool:
    # The workspace timer always zero-pads minutes (MM:SS), so requiring two
    # minute digits also rejects clock-style false positives like "5:02 PM".
    return re.search(r"\b\d{2}:[0-5]\d\b", screen) is not None


def _removed_workspace_copy_hidden(screen: str) -> bool:
    return all(copy not in screen for copy in REMOVED_INLINE_WORKSPACE_COPY)


def _capture(
    browser: BrowserSession,
    path: Path,
    screenshots: list[Path],
) -> None:
    if (
        not browser.screenshot(path)
        or not path.is_file()
        or path.stat().st_size == 0
    ):
        raise RuntimeError(f"could not capture required screenshot: {path}")
    screenshots.append(path)


def _focus_control(browser: BrowserSession, control: Any) -> None:
    browser._run(["eval", "(element) => element.focus()", control.ref])
