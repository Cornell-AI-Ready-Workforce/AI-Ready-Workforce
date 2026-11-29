"""Populate every unique key and observe the real COPY transformation without a database."""

from collections import defaultdict
from datetime import datetime, timezone
from unittest.mock import MagicMock

from sqlalchemy import UniqueConstraint


def unique_keys(table):
    return [table.primary_key, *(item for item in table.constraints if isinstance(item, UniqueConstraint)),
            *(index for index in table.indexes if index.unique)]


def populated_templates(tables):
    from scripts.scale_seed_clone import CATALOG_TABLES, HISTORY_TABLES
    templates = {}
    for table in tables:
        if table.name not in HISTORY_TABLES:
            continue
        columns = {column.name: column for key in unique_keys(table) for column in key.columns}
        row = {}
        for name, column in columns.items():
            if name == "tenant_id":
                value = "scale-0"
            elif name in {"reviewer_id", "model_id"} or any(
                foreign.column.table.name in CATALOG_TABLES for foreign in column.foreign_keys
            ):
                value = "fixed-catalog"
            elif name == "is_current":
                value = True
            elif column.type.python_type is int:
                value = 1
            else:
                # Opaque strings ensure the test proves the rewrite, rather than gaining UUID matches by accident.
                value = f"{table.name}:{name}"
            row[name] = value
        templates[table.name] = [row]
    templates["sessions"][0]["candidate_id"] = "person"
    templates["job_runs"][0].update(status="completed", job_type="generate")
    templates["score_runs"][0]["is_current"] = True
    templates["assessment_participants"][0]["launch_metadata"] = {"external_ref": {"participant_id": "person"}}
    templates["audit_logs"][0].update(created_at=datetime(2026, 1, 1, tzinfo=timezone.utc), actor_role="staff",
        action="create", resource_type="session", resource_id="subject", metadata={}, prev_hash="GENESIS")
    return templates


def copied_rows(monkeypatch, tables, templates, *, count=3):
    import random
    from scripts import scale_seed_clone
    fake = MagicMock()
    cursor = fake.begin.return_value.__enter__.return_value.connection.driver_connection.cursor.return_value.__enter__.return_value
    observed = defaultdict(list)

    def copy(command):
        name = command.split('"')[1]
        columns = [field.strip('"') for field in command.split('(', 1)[1].split(')', 1)[0].split(', ')]
        context = MagicMock()

        def write(values):
            observed[name].append({key: getattr(value, 'obj', value) for key, value in zip(columns, values, strict=True)})

        context.__enter__.return_value.write_row.side_effect = write
        return context

    cursor.copy.side_effect = copy
    monkeypatch.setattr(scale_seed_clone, "rebase_audit", lambda *_args: "original-tail")
    scale_seed_clone.clone_history(fake, tables, templates, {"scale-0", "fixed-catalog"},
                                   tenant="scale-0", count=count, rng=random.Random(406))
    return observed


def assert_unique_copies(tables, templates, copied):
    for table in tables:
        if table.name not in templates:
            continue
        rows = [*templates[table.name], *copied[table.name]]
        for key in unique_keys(table):
            values = [tuple(row[column.name] for column in key.columns) for row in rows]
            assert all(None not in value for value in values), (table.name, key.name, "unpopulated key")
            assert len(values) == len(set(values)), (table.name, key.name, "copied key collision")
