from contextlib import nullcontext

from app.db.session import SessionLocal

from app.models.organizations import OrganizationModel


def org_study_completion(tenant_id, run_id, *, db=None):
    # Isolated operational sessions must still read the shared registry.
    shared = db is not None and db.get_bind() is SessionLocal.kw["bind"]
    with nullcontext(db) if shared else SessionLocal() as registry:
        org = registry.get(OrganizationModel, tenant_id)
        if org is not None and org.study_entry_run_id == str(run_id):
            return org.study_completion_redirect_url, org.study_completion_code
    return None
