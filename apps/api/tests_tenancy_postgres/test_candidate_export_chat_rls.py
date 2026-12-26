"""Runtime-role negatives for the feedback_chat_messages section of the operator candidate-data.zip."""
import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_each_organization_section_holds_only_its_own_chat_rows(migrated_database_url, runtime_role_url):
    script = textwrap.dedent('''
        import io
        import json
        from datetime import datetime, timezone
        from uuid import uuid4
        from zipfile import ZipFile
        from sqlalchemy import text
        from app.core.principal_context import PlatformOperatorContext, PrincipalContext, with_principal
        from app.db.router import get_session_for_tenant
        from app.models.entities import FeedbackChatMessageModel
        from app.services import platform_operator_exports
        from app.services.org_directory import ensure_organization, list_organizations
        from helpers import create_frozen_session

        home, other = "chat_export_home_" + uuid4().hex, "chat_export_other_" + uuid4().hex
        def principal(tenant):
            return with_principal(PrincipalContext(tenant_id=tenant, user_id="staff_1", actor_type="staff", roles=("admin",)))
        messages, sessions = {}, {}
        for tenant in (home, other):
            ensure_organization(tenant)
            with principal(tenant):
                session = create_frozen_session(tenant_id=tenant, status="submitted")
                sessions[tenant] = str(session.id)
                with get_session_for_tenant(tenant) as db:
                    assert db.execute(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")).scalar() is False
                    assert db.execute(text("SELECT relforcerowsecurity FROM pg_class WHERE relname='feedback_chat_messages'")).scalar() is True
                    messages[tenant] = str(uuid4())
                    db.add(FeedbackChatMessageModel(id=messages[tenant], tenant_id=tenant, session_id=str(session.id),
                        role="candidate", text="PRIVATE_CHAT_" + tenant, created_at=datetime.now(timezone.utc),
                        llm_call_id=None, status="delivered"))
                    db.commit()

        def chat(files):
            return [(row["id"], row["tenant_id"], row["text"]) for row in map(json.loads, files["tables/feedback_chat_messages.jsonl"].splitlines())]

        # The chat read itself, given the other tenant's id and its known session: only chat RLS stands between them.
        def chat_read(as_tenant):
            with principal(as_tenant), get_session_for_tenant(other) as db:
                return db.scalars(platform_operator_exports._session_select(
                    FeedbackChatMessageModel, tenant_id=other, session_ids={sessions[other]})).all()
        assert [row.id for row in chat_read(other)] == [messages[other]]
        assert chat_read(home) == []

        real = list_organizations
        platform_operator_exports.list_organizations = lambda: [item for item in real() if item.organization_id in (home, other)]
        body = platform_operator_exports.build_operator_candidate_data_export(operator=PlatformOperatorContext(subject="operator@example.test"))
        with body, ZipFile(body) as archive:
            paths = {item["organization_id"]: item["archive_path"] for item in json.loads(archive.read("manifest.json"))["organizations"]}
            sections = {tenant: {name.removeprefix(path + "/"): archive.read(name) for name in archive.namelist() if name.startswith(path + "/")}
                        for tenant, path in paths.items()}
        assert set(sections) == {home, other}
        for tenant, foreign in ((home, other), (other, home)):
            assert chat(sections[tenant]) == [(messages[tenant], tenant, "PRIVATE_CHAT_" + tenant)]
            assert not any(("PRIVATE_CHAT_" + foreign).encode() in member for member in sections[tenant].values())
    ''')
    env = {**os.environ, "AIW_DATABASE_URL": runtime_role_url, "AIW_DATABASE_OWNER_URL": "",
           "AIW_SKIP_STARTUP_PROBE": "false", "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
           "AIW_MODEL_PROVIDER": "smoke", "LITELLM_MODE": "PRODUCTION", "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
           "PYTHONPATH": os.pathsep.join(("apps/api", "apps/api/tests", "packages/aiw-scoring/src"))}
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
