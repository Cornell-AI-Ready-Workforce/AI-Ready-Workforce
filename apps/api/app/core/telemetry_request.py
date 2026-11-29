"""Count driver executions across one HTTP request, including copied thread contexts."""

from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Lock

from starlette.routing import Route


@dataclass
class QueryCount:
    value: int = 0
    active: bool = True
    lock: Lock = field(default_factory=Lock)


_query_count: ContextVar[QueryCount | None] = ContextVar("telemetry_query_count", default=None)
_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"}


def count_query():
    counter = _query_count.get()
    if counter is not None:
        with counter.lock:
            if counter.active:
                counter.value += 1


class DatabaseRequestMetricsMiddleware:
    def __init__(self, app, runtime):
        self.app = app
        self.runtime = runtime

    async def __call__(self, scope, receive, send):
        runtime = self.runtime
        if scope["type"] != "http" or not runtime.enabled or runtime.fastapi_config["exclude"](scope):
            await self.app(scope, receive, send)
            return
        counter = QueryCount()
        token = _query_count.set(counter)
        status = 500
        failed = False

        async def response(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, response)
        except BaseException:
            failed = True
            raise
        finally:
            with counter.lock:
                counter.active = False
                value = counter.value
            _query_count.reset(token)
            route = scope.get("route")
            # Only the router-owned template is exported, never scope['path'].
            attributes = {
                "http.route": route.path if isinstance(route, Route) else "unmatched",
                "http.request.method": scope["method"] if scope["method"] in _METHODS else "OTHER",
                "outcome": "error" if failed or status >= 400 else "ok",
            }
            runtime.query_count.record(value, attributes)
