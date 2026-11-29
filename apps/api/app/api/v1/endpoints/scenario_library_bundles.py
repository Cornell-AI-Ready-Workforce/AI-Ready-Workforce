"""Operator scenario bundles: import, pull, push and revert library scenarios as whole revisions."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.api.v1.endpoints.org_portal import IdempotencyKey, Operator, PortalRoute, no_store
from app.schemas.scenario_bundles import (ScenarioBundleExport, ScenarioBundleImportRequest,
    ScenarioBundleImportResponse, ScenarioBundlePushRequest, ScenarioBundlePushResponse, ScenarioBundleRevertRequest,
    ScenarioRevisionListResponse)
from app.services import scenario_bundles

# The CLI calls the API directly, so the 8 KB BFF body limit does not apply here.
MAX_BUNDLE_BYTES = 2 * 1024 * 1024


def _refuse(status: int, code: str, detail: str) -> HTTPException:
    return HTTPException(status, {'error_code': code, 'detail': detail}, headers={'Cache-Control': 'private, no-store'})


class BundleRoute(PortalRoute):
    """Checks size and UTF-8 before FastAPI parses the JSON body, which it does before any dependency runs."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            if request.method == 'POST':
                declared = request.headers.get('content-length', '')
                if declared.isdigit() and int(declared) > MAX_BUNDLE_BYTES:
                    raise _refuse(413, 'bundle_too_large', f'Request body exceeds {MAX_BUNDLE_BYTES} bytes.')
                # A chunked body has no length; stop reading as soon as it passes the limit.
                chunks: list[bytes] = []
                size = 0
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_BUNDLE_BYTES:
                        raise _refuse(413, 'bundle_too_large', f'Request body exceeds {MAX_BUNDLE_BYTES} bytes.')
                    chunks.append(chunk)
                # Request.body() returns this cached body, as it does after its own read.
                body = request._body = b''.join(chunks)
                try:
                    body.decode('utf-8')
                except UnicodeDecodeError:
                    raise _refuse(422, 'bundle_not_utf8',
                                  'Request body must be UTF-8 JSON; send every material as UTF-8 text.') from None
            return await handler(request)

        return handle


router = APIRouter(prefix='/v1/operator/scenario-library', tags=['scenario-library'], route_class=BundleRoute,
                   dependencies=[Depends(no_store)])


@router.post('/scenarios/import', status_code=201, responses={200: {'model': ScenarioBundleImportResponse,
             'description': 'A dry run, or a replay of an earlier import with the same Idempotency-Key.'}})
def import_scenario_bundle(payload: ScenarioBundleImportRequest, operator: Operator, idempotency_key: IdempotencyKey,
                           response: Response) -> ScenarioBundleImportResponse:
    result, created = scenario_bundles.import_bundle(operator, payload, idempotency_key)
    if not created:
        response.status_code = 200
    return result


@router.get('/scenarios/{scenario_id}/bundle')
def export_scenario_bundle(scenario_id: UUID, operator: Operator,
                           version: Annotated[int | None, Query(ge=1)] = None) -> ScenarioBundleExport:
    return scenario_bundles.export_bundle(operator, scenario_id, version)


@router.get('/scenarios/{scenario_id}/revisions')
def list_scenario_revisions(scenario_id: UUID, operator: Operator) -> ScenarioRevisionListResponse:
    return scenario_bundles.list_revisions(operator, scenario_id)


@router.post('/scenarios/{scenario_id}/push')
def push_scenario_bundle(scenario_id: UUID, payload: ScenarioBundlePushRequest, operator: Operator) -> ScenarioBundlePushResponse:
    return scenario_bundles.push_bundle(operator, scenario_id, expected_version=payload.expected_version,
                                        dry_run=payload.dry_run, bundle=payload.bundle)


@router.post('/scenarios/{scenario_id}/revert')
def revert_scenario_bundle(scenario_id: UUID, payload: ScenarioBundleRevertRequest,
                           operator: Operator) -> ScenarioBundlePushResponse:
    return scenario_bundles.push_bundle(operator, scenario_id, expected_version=payload.expected_version,
                                        dry_run=payload.dry_run, revert_to=payload.version)
