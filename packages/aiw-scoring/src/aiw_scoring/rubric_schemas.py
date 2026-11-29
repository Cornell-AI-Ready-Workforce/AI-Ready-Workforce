"""Generate wire fields from rubric sources and authenticated schema fragments.

Existing pinned templates retain descriptions, enums and citation shapes. The
rubric's judge-source inventory selects required fields; conditional fragments
supply the declared library field. No legacy assembly code runs here.
"""

from aiw_scoring.library_assembly import schemas


def generate_schemas(spec, facts):
    return schemas(spec, facts)


def wire_schema(schema):
    """Strip local annotations without changing the generated stored schema."""
    return {name: value for name, value in schema.items() if not name.startswith("x-")}
