"""The LiteLLM proxy route of the legacy runner, as an engine_runner Transport.

send() posts one request body to <base>/chat/completions with the legacy headers,
timeout and TLS context (step_scorer_http.request_json), and maps the reply the same way:
any HTTP status gives a Response; OSError and HTTPException give a TransportError named
after the cause class, with the read-timeout and certificate-error flags. The retry,
repair and fresh-call limits stay in engine_runner. The key is never in repr or errors.
"""

import http.client
import ssl
import urllib.error
import urllib.request

from aiw_scoring.engine_runner import Response, TransportError

TIMEOUT = 600


class LiteLLMTransport:
    def __init__(self, base, key, ssl_context, timeout=TIMEOUT):
        self._url, self._key = base + "/chat/completions", key
        self._context, self._timeout = ssl_context, timeout

    def __repr__(self):
        return "LiteLLMTransport()"

    def send(self, body):
        request = urllib.request.Request(
            self._url,
            body,
            headers={
                "Authorization": f"Bearer {self._key}",
                "Cache-Control": "no-cache, no-store",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                request, timeout=self._timeout, context=self._context
            ) as response:
                return Response(response.status, response.read(), response.headers)
        except urllib.error.HTTPError as exc:
            raw = b""
            try:
                raw = exc.read()
            except OSError, http.client.HTTPException:
                pass
            finally:
                exc.close()
            return Response(exc.code, raw, exc.headers if exc.headers is not None else {})
        except (OSError, http.client.HTTPException) as exc:
            cause = getattr(exc, "reason", exc)
            return TransportError(
                type(cause if isinstance(cause, BaseException) else exc).__name__,
                timeout=isinstance(cause, TimeoutError),
                certificate=isinstance(cause, ssl.SSLCertVerificationError),
            )
