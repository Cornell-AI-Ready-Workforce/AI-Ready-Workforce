from __future__ import annotations

import json
import re
import time
from typing import Any

from app.sim.browser import BrowserSession
from scripts.candidate_workspace_qa.browser_controls import (
    _click_exact,
    _wait_for_control,
)


def _wait_for_active_element_name(
    browser: BrowserSession,
    *,
    expected_name: str,
    timeout_seconds: float = 5.0,
) -> bool:
    expression = """() => {
      const active = document.activeElement;
      const name = active?.getAttribute("aria-label") || active?.textContent || "";
      return `ACTIVE_ELEMENT=${name.trim()}`;
    }"""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        result = browser._run(["eval", expression])
        if f"ACTIVE_ELEMENT={expected_name}" in result.stdout:
            return True
        time.sleep(0.25)
    return False


def _visible_element_width(browser: BrowserSession, selector: str) -> float | None:
    expression = f"""() => {{
      const element = document.querySelector({json.dumps(selector)});
      return `ELEMENT_WIDTH=${{element?.getBoundingClientRect().width ?? 'missing'}}`;
    }}"""
    result = browser._run(["eval", expression])
    match = re.search(r"ELEMENT_WIDTH=([0-9.]+)", result.stdout)
    return float(match.group(1)) if match else None


def _active_file_mode_is(browser: BrowserSession, mode: str) -> bool:
    expression = """() => {
      const active = document.querySelector('[role=tab][data-active]');
      return `ACTIVE_FILE_MODE=${(active?.textContent || '').trim()}`;
    }"""
    result = browser._run(["eval", expression])
    return f"ACTIVE_FILE_MODE={mode}" in result.stdout


def _textbox_value_is(browser: BrowserSession, *, name: str, value: str) -> bool:
    expression = f"""() => {{
      const targetName = {json.dumps(name)};
      const expected = {json.dumps(value)};
      const element = Array.from(document.querySelectorAll('textarea, input')).find(
        (candidate) => candidate.getAttribute('aria-label') === targetName
      );
      return `TEXTBOX_VALUE_MATCHES=${{element?.value === expected}}`;
    }}"""
    result = browser._run(["eval", expression])
    return "TEXTBOX_VALUE_MATCHES=true" in result.stdout


def _strict_html_preview_isolated(browser: BrowserSession, *, title: str) -> bool:
    expression = f"""() => {{
      const expectedTitle = {json.dumps(f"Preview {title}")};
      const frame = Array.from(document.querySelectorAll('iframe')).find(
        (candidate) => candidate.getAttribute('title') === expectedTitle
      );
      const srcdoc = frame?.getAttribute('srcdoc') || '';
      const isolated = Boolean(frame)
        && frame.getAttribute('sandbox') === ''
        && !frame.sandbox.contains('allow-same-origin')
        && !frame.sandbox.contains('allow-scripts')
        && frame.referrerPolicy === 'no-referrer'
        && srcdoc.includes('Content-Security-Policy')
        && srcdoc.includes("default-src 'none'")
        && srcdoc.includes('Sandboxed HTML preview')
        && document.body.dataset.unsafe !== 'true';
      return `HTML_PREVIEW_ISOLATED=${{isolated}}`;
    }}"""
    result = browser._run(["eval", expression])
    return "HTML_PREVIEW_ISOLATED=true" in result.stdout


def _reopen_files(browser: BrowserSession, *, step: str) -> Any:
    snapshot = browser.snapshot()
    open_controls = [
        control
        for control in getattr(snapshot, "controls", ())
        if control.name == "Hide Files"
        and control.role == "button"
        and not control.disabled
    ]
    if len(open_controls) > 1:
        raise RuntimeError(
            f"{step} expected at most one enabled button named 'Hide Files'; "
            f"found {len(open_controls)}"
        )
    if open_controls:
        return snapshot

    snapshot = _wait_for_control(
        browser,
        name="Files",
        role="button",
        step=step,
    )
    return _click_exact(
        browser,
        snapshot,
        name="Files",
        step=step,
    )


def _mark_conversation_scroll(browser: BrowserSession) -> bool:
    expression = """() => {
      const element = document.querySelector('[data-cowork-conversation-scroll]');
      if (!element) return 'CONVERSATION_SCROLL_MARKED=false';
      element.scrollTop = Math.max(0, element.scrollHeight - element.clientHeight - 40);
      window.__coworkQaScrollElement = element;
      window.__coworkQaScrollTop = element.scrollTop;
      return `CONVERSATION_SCROLL_MARKED=${element.scrollTop > 0}`;
    }"""
    result = browser._run(["eval", expression])
    return "CONVERSATION_SCROLL_MARKED=true" in result.stdout


def _conversation_scroll_is_preserved(browser: BrowserSession) -> bool:
    expression = """() => {
      const element = document.querySelector('[data-cowork-conversation-scroll]');
      const preserved = element === window.__coworkQaScrollElement
        && element?.scrollTop === window.__coworkQaScrollTop;
      return `CONVERSATION_SCROLL_PRESERVED=${preserved}`;
    }"""
    result = browser._run(["eval", expression])
    return "CONVERSATION_SCROLL_PRESERVED=true" in result.stdout
