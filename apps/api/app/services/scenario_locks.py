"""Library family row lock taken inside a customer assignment transaction."""
from sqlalchemy import select, text

from app.models.instruments import TaskFamilyModel


def _scope_transaction_to_tenant(db, tenant_id):
    # Same GUCs the session listener sets at transaction begin; operator is the
    # actor type the library and customer RLS policies admit here.
    if db.get_bind().dialect.name == 'postgresql':
        db.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true), set_config('app.actor_type', 'operator', true)"),
            {'tenant': tenant_id})


def lock_library_family(db, library_id, tenant_id, scenario_id, *, read=False):
    """Lock the library family row inside the customer transaction; return (status, lifecycle, version).

    Retire and bundle push take the same row lock, so each either commits before
    this read (and is seen) or waits until the assignment has committed. The tenant
    setting switches to the library for this statement only, so the request keeps one connection.
    """
    _scope_transaction_to_tenant(db, library_id)
    family = db.execute(select(TaskFamilyModel.status, TaskFamilyModel.template_lifecycle_status, TaskFamilyModel.version).where(
        TaskFamilyModel.id == str(scenario_id), TaskFamilyModel.tenant_id == library_id).with_for_update(read=read)).one_or_none()
    _scope_transaction_to_tenant(db, tenant_id)
    return family
