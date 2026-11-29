"""Hardening contracts for the scripted-QA browser driver and the debrief helper.

* ``parse_snapshot`` recovers every ``ref`` and keeps only interactive controls.
* Navigation errors that ``playwright-cli`` reports through stdout raise
  ``BrowserError``; page text that merely contains the marker does not.
* ``request_candidate_debrief`` records the required self-assessment once and
  retries the debrief read.
"""

from __future__ import annotations

import json

import pytest
import requests

from app.sim.assessment_run import request_candidate_debrief
from app.sim.browser import BrowserError, BrowserSession, CliResult
from app.sim.snapshot import Snapshot, parse_snapshot

SAMPLE_SNAPSHOT = """\
- generic [active] [ref=e1]:
  - heading "Assessment Preflight" [level=1] [ref=e6]
  - checkbox "I understand the task" [ref=e31]
  - textbox "Assistant message" [ref=e50]
"""

PARSER_SNAPSHOT = """\
- generic [active] [ref=e1]:
  - heading "Assessment Preflight" [level=1] [ref=e6]
  - paragraph [ref=e7]: Confirm consent, assessment rules, and setup.
  - checkbox "I understand the task" [ref=e31]
  - button "Begin Assessment" [disabled] [ref=e42]
  - textbox "Assistant message" [ref=e50]
  - link "Open codebook" [ref=e60]
"""


# --------------------------------------------------------------------------- #
# Snapshot parsing                                                            #
# --------------------------------------------------------------------------- #


def test_parse_snapshot_extracts_nodes_and_controls() -> None:
    snap = parse_snapshot(PARSER_SNAPSHOT)
    assert isinstance(snap, Snapshot)
    # Refs are recovered.
    assert {"e1", "e6", "e7", "e31", "e42", "e50", "e60"} <= snap.refs
    # Controls are the interactive subset only (no heading/paragraph/generic).
    control_refs = {c.ref for c in snap.controls}
    assert control_refs == {"e31", "e42", "e50", "e60"}
    roles = {c.role for c in snap.controls}
    assert roles == {"checkbox", "button", "textbox", "link"}


# --------------------------------------------------------------------------- #
# Navigation errors reported through stdout                                   #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("already_opened", [False, True])
def test_navigation_stdout_error_marker_raises_browser_error(
    monkeypatch: pytest.MonkeyPatch,
    already_opened: bool,
) -> None:
    session = BrowserSession("navigation", cli_path="fake-cli", viewport=None)
    session._opened = already_opened

    def fake_run(args: list[str], *, timeout: float | None = None) -> CliResult:
        if args[0] in {"open", "goto"}:
            return CliResult(
                args=args,
                returncode=0,
                stdout=(
                    "### Error\n"
                    "Error: page.goto: net::ERR_CONNECTION_REFUSED at http://127.0.0.1:1/\n"
                    "Call log:\n"
                    "  - navigating to dead port\n"
                ),
                stderr="",
                snapshot_path=None,
            )
        return CliResult(
            args=args,
            returncode=0,
            stdout="",
            stderr="",
            snapshot_path=None,
            snapshot_text=SAMPLE_SNAPSHOT,
        )

    monkeypatch.setattr(session, "_run", fake_run)

    with pytest.raises(BrowserError, match="net::ERR_CONNECTION_REFUSED"):
        session.goto("http://127.0.0.1:1/")


def test_open_navigation_failure_still_allows_session_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = BrowserSession("navigation", cli_path="fake-cli", viewport=None)
    calls: list[list[str]] = []

    def fake_run(args: list[str], *, timeout: float | None = None) -> CliResult:
        calls.append(args)
        return CliResult(
            args=args,
            returncode=0,
            stdout=(
                "### Error\n"
                "Error: page.goto: net::ERR_CONNECTION_REFUSED at http://127.0.0.1:1/\n"
            )
            if args[0] == "open"
            else "",
            stderr="",
            snapshot_path=None,
        )

    monkeypatch.setattr(session, "_run", fake_run)

    with pytest.raises(BrowserError, match="net::ERR_CONNECTION_REFUSED"):
        session.goto("http://127.0.0.1:1/")
    session.close()

    assert calls == [
        ["open", "http://127.0.0.1:1/"],
        ["close"],
    ]


def test_navigation_ignores_error_marker_inside_inline_snapshot_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = BrowserSession("navigation", cli_path="fake-cli", viewport=None)
    session._opened = True

    def fake_run(args: list[str], *, timeout: float | None = None) -> CliResult:
        return CliResult(
            args=args,
            returncode=0,
            stdout=(
                "### Snapshot\n"
                "```yaml\n"
                "- paragraph [ref=e1]: The page says ### Error inline\n"
                "```\n"
            )
            if args[0] == "goto"
            else "",
            stderr="",
            snapshot_path=None,
            snapshot_text=SAMPLE_SNAPSHOT if args[0] == "snapshot" else None,
        )

    monkeypatch.setattr(session, "_run", fake_run)

    snapshot = session.goto("http://localhost:3024/x")

    assert any(control.ref == "e31" for control in snapshot.controls)


def test_action_and_snapshot_do_not_treat_page_error_text_as_navigation_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = BrowserSession("page-text", cli_path="fake-cli", viewport=None)
    session._opened = True

    def fake_run(args: list[str], *, timeout: float | None = None) -> CliResult:
        return CliResult(
            args=args,
            returncode=0,
            stdout="Page content includes the literal ### Error marker.",
            stderr="",
            snapshot_path=None,
            snapshot_text=SAMPLE_SNAPSHOT,
        )

    monkeypatch.setattr(session, "_run", fake_run)

    snapshot = session.snapshot()
    result_text, acted_snapshot = session.act(["click", "e31"])

    assert any(control.ref == "e31" for control in snapshot.controls)
    assert any(control.ref == "e31" for control in acted_snapshot.controls)
    assert "### Error" in result_text


# --------------------------------------------------------------------------- #
# playwright-cli >= 0.1.14 prints snapshots inline instead of a file link     #
# --------------------------------------------------------------------------- #

_INLINE_CLI_STDOUT = (
    "### Ran Playwright code\n"
    "```js\n"
    "await page.goto('http://localhost:3024/x');\n"
    "```\n"
    "### Page\n"
    "- Page URL: http://localhost:3024/x\n"
    "- Page Title: AI-Ready Workforce\n"
    "### Snapshot\n"
    "```yaml\n"
    "- generic [active] [ref=e1]:\n"
    '  - heading "Assessment Attempt 1 Preflight" [level=1] [ref=e6]\n'
    '  - button "Begin Assessment" [ref=e8]\n'
    "```\n"
)


# --------------------------------------------------------------------------- #
# request_candidate_debrief self-assessment                                   #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("save_status", [201, 409])
def test_debrief_records_self_assessment_and_retries(monkeypatch, save_status):
    def response(status, payload):
        result = requests.Response()
        result.status_code = status
        result._content = json.dumps(payload).encode()
        return result

    responses = iter([
        response(409, {"detail": "self_assessment_required"}),
        response(200, {"session_id": "sess-1"}),
    ])
    calls = []

    def get(url, *, headers, timeout):
        assert url == "http://api.test/v1/assessment-sessions/sess-1/debrief"
        assert headers == {"Authorization": "Bearer cand-token"}
        calls.append("get")
        return next(responses)

    def post(url, *, headers, json, timeout):
        assert url == "http://api.test/v1/assessment-sessions/sess-1/self-assessment"
        assert headers == {"Authorization": "Bearer cand-token"}
        assert json == {"rating": 3, "comment": None}
        calls.append("post")
        return response(save_status, {"detail": "self_assessment_already_recorded"})

    monkeypatch.setattr("app.sim.assessment_run.requests.get", get)
    monkeypatch.setattr("app.sim.assessment_run.requests.post", post)
    debrief = request_candidate_debrief("http://api.test", "cand-token", "sess-1")
    assert debrief.status_code == 200
    assert debrief.json() == {"session_id": "sess-1"}
    assert calls == ["get", "post", "get"]


@pytest.mark.parametrize("detail", ["self_assessment_closed", "session_not_submitted"])
def test_debrief_rejects_other_self_assessment_conflicts(monkeypatch, detail):
    from unittest.mock import Mock

    get = Mock(return_value=Mock(status_code=409, json=lambda: {"detail": "self_assessment_required"}))
    post = Mock(return_value=Mock(status_code=409, json=lambda: {"detail": detail}))
    monkeypatch.setattr("app.sim.assessment_run.requests.get", get)
    monkeypatch.setattr("app.sim.assessment_run.requests.post", post)
    with pytest.raises(RuntimeError, match="self_assessment.*status=409"):
        request_candidate_debrief("http://api.test", "cand-token", "sess-1")
    assert get.call_count == 1
