"""`scenarios check DIR`: run the server's import build over a scenario folder, with no database and no network.

The check runs the import code of this checkout. Only an import dry run (`scenarios import` without --yes) proves
that a deployed server accepts the bundle.
"""

import json
import os
from pathlib import Path

from aiw_ops_lib.house_rules import findings
from aiw_ops_lib.core import INPUT, PROGRAM, OpsError
from aiw_ops_lib.scenario_bundles import read_folder
from aiw_ops_lib.scoring_folder import wording_review

# App settings need a database URL at import. The build opens no connection, and the check must never inherit a
# real AIW_DATABASE_URL, so it assigns this one.
OFFLINE_DATABASE_URL = 'sqlite+pysqlite:///:memory:'
CHECKER = 'scenario-check'


def check(args) -> dict:
    root = Path(args.dir).absolute()
    bundle = read_folder(root)
    previous_database_url = os.environ.get('AIW_DATABASE_URL')
    os.environ['AIW_DATABASE_URL'] = OFFLINE_DATABASE_URL
    try:
        # The app loads for this command only, so the other commands stay HTTP-only.
        from fastapi import HTTPException
        from pydantic import ValidationError

        from app.core.security import UserContext
        from app.schemas.scenario_bundles import ScenarioBundle
        from app.services.scenario_bundle_builder import build_scenario_content
        from app.services.scenario_bundle_rules import digest

        user = UserContext(role='admin', user_id=CHECKER, organization_id=CHECKER, org_slug=CHECKER)
        # The server validates the request body before the build; the check names the first field it refuses.
        try:
            ScenarioBundle.model_validate(bundle)
        except ValidationError as exc:
            error = exc.errors()[0]
            raise OpsError(f'Import refuses {root}: {".".join(map(str, error["loc"]))}: {error["msg"]}', INPUT,
                           f'Fix the folder, then run: {PROGRAM} scenarios check DIR', 422,
                           {'error_code': 'validation_error'}) from None
        try:
            bundle_digest = digest(bundle)
            built = build_scenario_content(bundle, user=user, version=1, bundle_digest=bundle_digest,
                                           refuse_unknown_flow_keys=True)
        except HTTPException as exc:
            body = exc.detail if isinstance(exc.detail, dict) else {'detail': exc.detail}
            raise OpsError(f'Import refuses {root}: {json.dumps(body.get("detail"))}', INPUT,
                           f'Fix the folder, then run: {PROGRAM} scenarios check DIR', exc.status_code,
                           {'error_code': body['error_code']} if body.get('error_code') else None) from None
        attempts = {}
        for attempt in built.family.flow_config.attempts:
            assert attempt.source_pack_id is not None
            materials = built.packs[attempt.source_pack_id].materials
            attempts[attempt.key] = {'materials': len(materials), 'primary_source': [
                material.id for material in materials if material.metadata.get('primary_source') is True]}
        flow = built.family.flow_config
        return {'ok': True, 'dir': str(root), 'digest': bundle_digest, 'status': 'published' if built.published else 'draft',
                'attempts': attempts, 'deliverable_labels': flow.deliverable_labels, 'warnings': findings(bundle),
                'primary_source_label': flow.primary_source_label, **wording_review(bundle.get('scoring'))}
    finally:
        if previous_database_url is None:
            os.environ.pop('AIW_DATABASE_URL', None)
        else:
            os.environ['AIW_DATABASE_URL'] = previous_database_url
