from uuid import UUID

from sqlalchemy.dialects import postgresql

from app.repositories.session_reads import session_gates


def test_close_binds_large_session_set_as_one_parameter():
    ids = [str(UUID(int=i)) for i in range(65_536)]
    parameters = []

    class Capture:
        def execute(self, query):
            compiled = query.compile(dialect=postgresql.dialect(), compile_kwargs={"render_postcompile": True})
            parameters.extend(compiled.params.values())
            return self

        def mappings(self):
            return []

    session_gates(Capture(), "tenant_a", ids)
    arrays = [value for value in parameters if isinstance(value, list)]
    assert len(parameters) == 2
    assert len(arrays) == 1 and set(arrays[0]) == set(ids)
