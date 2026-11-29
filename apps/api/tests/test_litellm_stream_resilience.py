"""Cleanup diagnostics preserve the stream's original outcome."""

import threading

import pytest

from litellm_stream_helpers import FakeStream, chunks_for
from test_litellm_stream import CONTEXT, TOOLS
from test_litellm_stream import streamed as streamed
from app.providers.workspace_turn_cancellation import observe_turn_cancellation
from app.services.candidate_workspace_turn.errors import CandidateWorkspaceAssistantTurnError, _AssistantTurnCancelled


@pytest.mark.parametrize("cleanup_fault", ["join_error", "still_running"])
@pytest.mark.parametrize("stream_error", [False, True], ids=["result", "exception"])
def test_cleanup_failure_preserves_stream_outcome(streamed, monkeypatch, caplog, cleanup_fault, stream_error):
    provider, _recorded, _calls, outcomes = streamed
    chunks = chunks_for({"choices": [{"message": {"content": "Done."}}]})
    outcomes.append(FakeStream([] if stream_error else chunks,
                               error=ValueError("original stream failure") if stream_error else None))

    class FailedCleanupThread(threading.Thread):
        def join(self, timeout=None):
            super().join(timeout)
            if cleanup_fault == "join_error":
                raise RuntimeError("PRIVATE_CLEANUP_FAILURE")

        def is_alive(self):
            return cleanup_fault == "still_running" or super().is_alive()

    monkeypatch.setattr("app.providers.litellm_stream.Thread", FailedCleanupThread)
    if stream_error:
        with pytest.raises(ValueError, match="original stream failure"):
            provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT)
    else:
        assert provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT).content == "Done."
    assert "provider_litellm_stream_cleanup_failed" in caplog.text
    assert "PRIVATE_CLEANUP_FAILURE" not in caplog.text


@pytest.mark.parametrize("error", [_AssistantTurnCancelled(), CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed")])
def test_stream_poll_propagates_non_database_state_failure(streamed, error):
    provider, _recorded, _calls, outcomes = streamed
    outcomes.append(FakeStream(chunks_for({"choices": [{"message": {"content": "Done."}}]})))

    def fail_state_check():
        raise error

    with observe_turn_cancellation(fail_state_check), pytest.raises(type(error)) as caught:
        provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT)
    assert caught.value is error
