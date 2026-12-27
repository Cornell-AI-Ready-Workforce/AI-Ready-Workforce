from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID

from sqlalchemy.dialects import postgresql

from app.repositories.session_reads import session_gates
from app.services.org_dashboard import employee_population


def _parameters(query):
    return query.compile(dialect=postgresql.dialect(), compile_kwargs={"render_postcompile": True}).params.values()


def test_close_binds_large_session_set_as_one_parameter():
    ids = [str(UUID(int=i)) for i in range(65_536)]
    parameters = []

    class Capture:
        def execute(self, query):
            parameters.extend(_parameters(query))
            return self

        def mappings(self):
            return []

    session_gates(Capture(), "tenant_a", ids)
    arrays = [value for value in parameters if isinstance(value, list)]
    assert len(parameters) == 2
    assert len(arrays) == 1 and set(arrays[0]) == set(ids)


def test_employee_population_parameter_counts_do_not_grow():
    def counts(size):
        roots = [SimpleNamespace(id=f"root{i}", attempt_group_id=f"group{i}", session_id=f"session{i}",
                                 run_id="run", revoked_at=None, is_preview=False) for i in range(size)]
        run = SimpleNamespace(id="run", attempt_keys=["first"])
        db = MagicMock()
        db.execute.return_value.__iter__.return_value = [(root, MagicMock(), run) for root in roots]
        db.scalars.return_value = roots
        assert len(employee_population(db, "tenant_a")) == size
        return [len(_parameters(call.args[0])) for call in db.method_calls]

    assert counts(2) == counts(20)
