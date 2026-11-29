"""Item 6: every API route has one retired-protocol disposition in retired_route_policy, or is pending."""

import importlib.util

from fastapi import FastAPI, WebSocket
from fastapi.responses import PlainTextResponse
from fastapi.routing import APIRoute, iter_route_contexts
from starlette.routing import Mount, Route

import app.main as production_main
from retired_route_policy import DISPOSITIONS, NOT_APPLICABLE, PENDING, PENDING_CEILING, REFUSES


def _production_app() -> FastAPI:
    """A new app from app/main.py, so a probe route another test adds to the shared app cannot reach the walk."""
    spec = importlib.util.spec_from_file_location("retired_route_policy_main", production_main.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.app


app = _production_app()


# FastAPI's own schema and docs pages, at the top level only.
DOCS_ROUTES = frozenset({"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"})


def app_routes(application: FastAPI) -> set[str]:
    return _routes(application.routes, "")


def _routes(routes: list, prefix: str) -> set[str]:
    """Each endpoint as "METHOD /path". A mount is walked under its prefix; any other route type is reported."""
    found: set[str] = set()
    for context in iter_route_contexts(routes):
        route, path = context.original_route, prefix + (context.path or "")
        if isinstance(route, APIRoute):
            found |= {f"{method} {path}" for method in context.methods or ()}
        elif isinstance(route, Mount) and route.routes:
            found |= _routes(route.routes, path)
        elif not (isinstance(route, Route) and not prefix and path in DOCS_ROUTES):
            found.add(f"UNSUPPORTED {type(route).__name__} {path}")
    return found


def policy_violations(
    routes: set[str], dispositions: dict[str, frozenset[str]], pending: frozenset[str], pending_ceiling: int,
) -> list[str]:
    declared = [route for group in dispositions.values() for route in group]
    known = set(declared) | pending
    return [
        *(f"two dispositions: {route}" for route in sorted({r for r in declared if declared.count(r) > 1})),
        *(f"pending and declared: {route}" for route in sorted(pending & set(declared))),
        *(f"no disposition: {route}" for route in sorted(routes - known)),
        *(f"not a route: {route}" for route in sorted(known - routes)),
        *([f"pending size {len(pending)} != PENDING_CEILING {pending_ceiling}"] if len(pending) != pending_ceiling else []),
    ]


def test_every_route_has_one_disposition_or_is_pending() -> None:
    assert policy_violations(app_routes(app), DISPOSITIONS, PENDING, PENDING_CEILING) == []


def test_a_new_route_without_a_disposition_fails() -> None:
    probe = FastAPI()

    @probe.post("/v1/sessions/{session_id}/new-write")
    def new_write(session_id: str) -> None:
        return None

    routes = app_routes(app) | app_routes(probe)
    assert policy_violations(routes, DISPOSITIONS, PENDING, PENDING_CEILING) == [
        "no disposition: POST /v1/sessions/{session_id}/new-write",
    ]


def test_a_removed_declaration_fails() -> None:
    dispositions = {**DISPOSITIONS, "refuses": REFUSES - {"GET /v1/reports/{session_id}"}}
    assert policy_violations(app_routes(app), dispositions, PENDING, PENDING_CEILING) == [
        "no disposition: GET /v1/reports/{session_id}",
    ]


def test_the_pending_list_only_shrinks() -> None:
    dispositions = {**DISPOSITIONS, "not_applicable": NOT_APPLICABLE - {"GET /health"}}
    assert policy_violations(app_routes(app), dispositions, PENDING | {"GET /health"}, PENDING_CEILING) == [
        f"pending size {PENDING_CEILING + 1} != PENDING_CEILING {PENDING_CEILING}",
    ]


def test_a_shrink_must_lower_the_ceiling() -> None:
    route = sorted(PENDING)[0]
    dispositions = {**DISPOSITIONS, "not_applicable": NOT_APPLICABLE | {route}}
    assert policy_violations(app_routes(app), dispositions, PENDING - {route}, PENDING_CEILING) == [
        f"pending size {PENDING_CEILING - 1} != PENDING_CEILING {PENDING_CEILING}",
    ]


def _probe_violations(probe: FastAPI) -> list[str]:
    return policy_violations(app_routes(app) | app_routes(probe), DISPOSITIONS, PENDING, PENDING_CEILING)


def test_a_mounted_application_endpoint_fails() -> None:
    probe, mounted = FastAPI(), FastAPI(openapi_url=None)

    @mounted.get("/items/{item_id}")
    def read_item(item_id: str) -> None:
        return None

    probe.mount("/v1/mounted", mounted)
    assert _probe_violations(probe) == ["no disposition: GET /v1/mounted/items/{item_id}"]


def test_a_websocket_route_fails() -> None:
    probe = FastAPI()

    @probe.websocket("/v1/sessions/{session_id}/stream")
    async def stream(websocket: WebSocket) -> None:
        return None

    assert _probe_violations(probe) == ["no disposition: UNSUPPORTED APIWebSocketRoute /v1/sessions/{session_id}/stream"]


def test_a_plain_starlette_route_fails() -> None:
    probe = FastAPI()
    probe.router.routes.append(Route("/v1/plain", lambda request: PlainTextResponse("")))
    assert _probe_violations(probe) == ["no disposition: UNSUPPORTED Route /v1/plain"]
