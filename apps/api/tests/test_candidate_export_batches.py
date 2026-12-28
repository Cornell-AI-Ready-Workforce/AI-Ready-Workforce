import json

from sqlalchemy import event

from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import engine
from app.services import platform_operator_exports
from app.services.retired_score_exports import RetiredScoreRows
from helpers import create_frozen_session


def test_operator_export_holds_one_batch_of_rows(client, monkeypatch) -> None:
    del client
    for index in range(3):
        create_frozen_session(candidate_id=f"batched-{index}")
    principal = PrincipalContext(tenant_id="tenant_a", user_id="operator", actor_type="staff")
    with with_principal(principal):
        expected = platform_operator_exports.read_tenant_candidate_data("tenant_a")
    batches: list[int] = []
    cursors: list[int] = []
    table = RetiredScoreRows.table

    def record(self, model, rows, excluded):
        batches.append(len(rows))
        return table(self, model, rows, excluded)

    def record_cursor(_conn, _cursor, _statement, _parameters, context, _many):
        if size := context.execution_options.get("yield_per"):
            cursors.append(size)

    monkeypatch.setattr(RetiredScoreRows, "table", record)
    monkeypatch.setattr(platform_operator_exports, "_SESSION_BATCH", 1)
    monkeypatch.setattr(platform_operator_exports, "_ROW_BATCH", 1)
    event.listen(engine, "before_cursor_execute", record_cursor)
    try:
        with with_principal(principal):
            assert platform_operator_exports.read_tenant_candidate_data("tenant_a") == expected
    finally:
        event.remove(engine, "before_cursor_execute", record_cursor)
    assert max(batches) == 1
    # Without a database cursor for each table, the driver holds every row.
    assert cursors == [1] * len(json.loads(expected["manifest.json"])["tables"])


def test_operator_export_without_disk_space_is_unavailable(client, operator_headers, monkeypatch) -> None:
    def no_space(**_kwargs):
        raise OSError("no space")

    monkeypatch.setattr(platform_operator_exports, "TemporaryFile", no_space)
    assert client.get("/v1/operator/candidate-data.zip", headers=operator_headers).status_code == 503
