from concurrent.futures import ThreadPoolExecutor
from threading import Event, Semaphore

from anyio import to_thread

from test_candidate_workspace_dictation import _session


def test_hung_dictations_leave_threads_for_other_requests(client, candidate_headers, monkeypatch) -> None:
    session_id = _session(mode="internal_test", is_preview=True)
    release, started = Event(), Semaphore(0)

    def hang(*_args, **_kwargs):
        started.release()
        assert release.wait(timeout=30)
        return {"transcript_text": "Text.", "transcription_model": "model", "request_id": "request"}

    async def limit_shared_threads(total: int) -> None:
        to_thread.current_default_thread_limiter().total_tokens = total

    def dictate():
        return client.post(
            f"/v1/sessions/{session_id}/workspace/dictation/transcribe", headers=candidate_headers,
            data={"duration_ms": "1250"}, files={"file": ("dictation.webm", b"audio", "audio/webm")})

    monkeypatch.setattr("app.services.workspace_dictation.transcribe_oral_response", hang)
    # With two shared threads, two hung calls on those threads would stop the read.
    with client, ThreadPoolExecutor(3) as pool:
        client.portal.call(limit_shared_threads, 2)
        try:
            dictations = [pool.submit(dictate) for _ in range(2)]
            assert all(started.acquire(timeout=10) for _ in dictations)
            read = pool.submit(client.get, f"/v1/sessions/{session_id}", headers=candidate_headers)
            assert read.result(timeout=10).status_code == 200
        finally:
            release.set()
        assert [dictation.result(timeout=10).status_code for dictation in dictations] == [201, 201]
