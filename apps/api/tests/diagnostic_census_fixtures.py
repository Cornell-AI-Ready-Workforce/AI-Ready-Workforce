"""Rows and complete-line privacy checks for the edit and cache production reads."""

from datetime import timedelta
import json
import re

from sqlalchemy import text

from app.content.document_compilation import compile_document_v1
from app.content.formats import canonical_write
from app.services.assistant_changeset_errors import changeset_compile_error_result
from tests.latency_census_fixtures import HEAD as HEAD, SECRET, LatencySeed
from scripts.apply_schema_one_shot import ONE_SHOTS_DIR

MARKER = SECRET + " private@"


class DiagnosticSeed(LatencySeed):
    def artifact(self, tenant, session, *, format="text", status="active", age=0):
        artifact, revision = self.identity(), self.identity()
        content = (
            compile_document_v1(MARKER, presentation_type="document", material_id=artifact)
            if format == "document_v1"
            else MARKER
        )
        metadata = {"path": MARKER + "/" + revision}
        if format == "source_html_v1":
            content = (
                '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
                f"<title>{MARKER}</title>\n</head>\n<body><p>{MARKER}</p></body>\n</html>\n"
            )
            metadata["content_mode"] = format
            content, _ = canonical_write(content, metadata)
        self.conn.execute(
            text("""INSERT INTO candidate_workspace_artifacts
            (artifact_id,tenant_id,session_id,artifact_type,title,status,latest_revision_id,
             created_by_actor,created_at,updated_at)
            VALUES (:artifact,:tenant,:session,:marker,:marker,:status,:revision,'system',:at,:at)"""),
            dict(
                artifact=artifact,
                revision=revision,
                tenant=tenant,
                session=session,
                marker=MARKER,
                status=status,
                at=self.now - timedelta(days=age),
            ),
        )
        self.conn.execute(
            text("""INSERT INTO candidate_workspace_artifact_revisions
            (revision_id,tenant_id,session_id,artifact_id,revision_number,content,content_hash,metadata,
             created_by_actor,creation_reason,format,created_at)
            VALUES (:revision,:tenant,:session,:artifact,1,CAST(:body AS json),:hash,CAST(:metadata AS json),
                    'system','system_seed',:format,:at)"""),
            dict(
                revision=revision,
                artifact=artifact,
                tenant=tenant,
                session=session,
                format=format,
                body=json.dumps(content),
                metadata=json.dumps(metadata),
                hash="a" * 64,
                at=self.now - timedelta(days=age),
            ),
        )
        return revision

    def invocation(
        self,
        tenant,
        session,
        turn,
        step,
        *,
        tool="edit",
        arguments=None,
        result=None,
        error=None,
        status="completed",
        at=None,
    ):
        if result is None and status == "completed":
            if error is not None:
                result = changeset_compile_error_result(tool_name=tool, error_code=error, error_detail=MARKER)
            elif tool in {"edit", "write"}:
                result = {
                    "changeset_id": self.identity(),
                    "status": "applied",
                    "summary": MARKER,
                    "operation_count": 1,
                    "supersedes_changeset_id": None,
                    "instruction_length": len(MARKER),
                    "compiled_sha256": "a" * 64,
                }
            else:
                raise ValueError("non-mutation fixtures require an explicit result")
        if tool in {"edit", "write"} and isinstance(arguments, dict):
            arguments = {"summary": MARKER, "rationale": MARKER, **arguments}
        invocation = self.tool(
            tenant,
            session,
            turn,
            step,
            name=tool,
            status=status,
            error=error if status == "failed" else None,
            result=result,
        )
        self.conn.execute(
            text("""UPDATE candidate_workspace_tool_invocations
            SET arguments=CAST(:args AS json), created_at=:at, updated_at=:at,
                completed_at=CASE WHEN status='requested' THEN NULL ELSE :at END
            WHERE invocation_id=:id"""),
            dict(
                id=invocation,
                args=json.dumps(arguments if arguments is not None else {"text": MARKER}),
                at=at if at is not None else self.now,
            ),
        )
        return invocation

    def observed_call(
        self,
        tenant,
        session,
        turn,
        step=0,
        *,
        at=None,
        cached=None,
        prompt=20_000,
        observed=True,
        latency=100,
        role="system",
        model="gemini/test",
        params=None,
        **kwargs,
    ):
        if params is None:
            params = {"prompt_messages": [{"role": role, "content": MARKER}], "text": MARKER}
        call = self.call(
            tenant,
            session,
            turn=turn,
            step=step,
            params=params,
            body=json.dumps({"text": MARKER}),
            latency=latency,
            **kwargs,
        )
        self.conn.execute(
            text("""UPDATE llm_call_records SET created_at=:at, first_chunk_ms=:chunk,
            cached_tokens=:cached, prompt_tokens=:prompt, model_id_called=:marker,
            model_id_served=:model, upstream_model=:model, hedge_role=NULL, thought_heading=:marker
            WHERE id=:id"""),
            dict(
                id=call,
                at=at if at is not None else self.now,
                chunk=25 if observed else None,
                cached=cached,
                prompt=prompt,
                marker=MARKER,
                model=model,
            ),
        )
        return call


def cell(*values):
    return "__".join(str(value) for value in values)


def edit_group(
    *,
    tool="edit",
    outcome="recovered_error",
    error="edit_text_not_found",
    mode="text",
    format="text",
    status="active",
    read="none",
    grep="false",
    entries="1",
    size="1_99",
    period="on_or_after_20261111",
):
    return cell(tool, outcome, error, mode, format, status, read, grep, entries, size, period)


def assert_private(lines, prefix, seed):
    # Models alone may contain the extra ASCII characters the production contract permits.
    grammar = re.compile(
        re.escape(prefix) + r"tenant=[A-Za-z0-9][A-Za-z0-9_-]{0,99} "
        r"section=[a-z0-9_]+ group=[A-Za-z0-9._/:-]+ metric=[a-z_]+ n=\d+"
        r"(?: p50=-?\d+\.\d{3} p90=-?\d+\.\d{3} p95=-?\d+\.\d{3} max=-?\d+\.\d{3})?"
    )
    assert lines
    for value in lines:
        assert grammar.fullmatch(value), value
        assert SECRET not in value and MARKER not in value
        assert "a" * 64 not in value
        assert not any(identifier in value for identifier in seed.ids)
        if " p50=" in value:
            assert int(re.search(r" n=(\d+)", value)[1]) >= 5


def body_notices(conn, filename, *, bind=True):
    """Run the actual body in a savepoint around owner-seeded rows, then undo its settings."""
    body = (ONE_SHOTS_DIR / filename).read_text().split("BEGIN;\n", 1)[1].rsplit("ROLLBACK;", 1)[0]
    body = body.replace("SET TRANSACTION READ ONLY;\n", "", 1)
    if not bind:
        original = body
        body = body.replace(
            "set_config('app.current_tenant_id', tenant, true)", "set_config('app.current_tenant_id', '', true)"
        )
        assert body != original
    received = []
    driver = conn.connection.driver_connection
    handler = lambda diagnostic: received.append(diagnostic.message_primary)
    driver.add_notice_handler(handler)
    try:
        with conn.begin_nested() as savepoint:
            # SQLAlchemy routes NOTICE percent signs through psycopg's placeholder parser.
            conn.exec_driver_sql(body.replace("%", "%%"))
            savepoint.rollback()
    finally:
        driver.remove_notice_handler(handler)
    return received
