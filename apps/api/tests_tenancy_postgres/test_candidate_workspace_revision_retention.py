"""Candidate workspace revision bodies purge without weakening immutable lineage."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ProgrammingError

from app.core.principal_context import PrincipalContext, with_principal
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceSaveError
from app.repositories.sql_store import SQLStore
from app.repositories.sqlalchemy_repositories import SQLAlchemySessionRepository

from tests_tenancy_postgres.test_event_stream_append_only import _factory, _seed_session


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_restore_rejects_cross_tenant_session_and_source_revision(owner_engine, runtime_engine):
    from app.content.candidate_workspace_identity import workspace_content_hash

    target_tenant = "tenant_restore_target"
    own_tenant = "tenant_restore_candidate"
    target_session = _seed_session(owner_engine, target_tenant)
    own_session = _seed_session(owner_engine, own_tenant)
    target = _seed_revision(owner_engine, tenant_id=target_tenant, session_id=target_session)
    original = _seed_revision(owner_engine, tenant_id=own_tenant, session_id=own_session)
    factory = _factory(runtime_engine)
    runtime_store = SQLStore(session_factory=factory, tenant_session_factory=factory)
    candidate = PrincipalContext(tenant_id=own_tenant, user_id="cand", actor_type="candidate_session", roles=("candidate",))
    with with_principal(candidate):
        assert runtime_store.list_candidate_workspace_artifact_revisions(target["artifact_id"]) == []
        with pytest.raises(CandidateWorkspaceSaveError, match="session_not_found"):
            runtime_store.save_candidate_workspace_revision(
                tenant_id=candidate.tenant_id, candidate_id=candidate.user_id,
                session_id=target_session, artifact_id=target["artifact_id"],
                base_revision_id=target["revision_id"], base_content_hash=target["content_hash"],
                restored_from_revision_id=target["revision_id"], content=None, client_save_id=str(uuid4()),
            )
        # The forged arguments match the target row; only the principal's RLS scope can refuse it.
        with pytest.raises(CandidateWorkspaceSaveError, match="session_not_found"):
            runtime_store.save_candidate_workspace_revision(
                tenant_id=target_tenant, candidate_id=candidate.user_id,
                session_id=target_session, artifact_id=target["artifact_id"],
                base_revision_id=target["revision_id"], base_content_hash=target["content_hash"],
                restored_from_revision_id=target["revision_id"], content=None, client_save_id=str(uuid4()),
            )
        current_id = str(uuid4())
        current = {
            **runtime_store.candidate_workspace_artifact_revisions[original["revision_id"]],
            "revision_id": current_id, "parent_revision_id": original["revision_id"],
            "revision_number": 8, "content": "Current content", "content_hash": workspace_content_hash("Current content"),
            "created_by_actor": "system", "created_by_subject": None,
            "creation_reason": "system_seed", "client_save_id": None,
        }
        runtime_store.candidate_workspace_artifact_revisions[current_id] = current
        artifact = runtime_store.candidate_workspace_artifacts[original["artifact_id"]]
        runtime_store.candidate_workspace_artifacts[artifact["artifact_id"]] = {**artifact, "latest_revision_id": current_id}
        request = dict(
            tenant_id=candidate.tenant_id, candidate_id=candidate.user_id,
            session_id=own_session, artifact_id=artifact["artifact_id"],
            base_revision_id=current_id, base_content_hash=current["content_hash"],
            content=None, client_save_id=str(uuid4()),
        )
        with pytest.raises(CandidateWorkspaceSaveError, match="revision_not_found"):
            runtime_store.save_candidate_workspace_revision(**request, restored_from_revision_id=target["revision_id"])
        restored_id = runtime_store.save_candidate_workspace_revision(**request, restored_from_revision_id=original["revision_id"])
        assert runtime_store.candidate_workspace_artifact_revisions[restored_id]["content"] == "sensitive revision body"
        assert len([row for row in runtime_store.candidate_workspace_artifact_revisions.values()
                    if row["artifact_id"] == artifact["artifact_id"]]) == 3

    with with_principal(PrincipalContext(
        tenant_id=target_tenant, user_id="cand", actor_type="candidate_session", roles=("candidate",),
    )):
        assert [
            row["revision_id"]
            for row in runtime_store.list_candidate_workspace_artifact_revisions(target["artifact_id"])
        ] == [target["revision_id"]]
        with factory() as db:
            assert db.scalar(text(
                "SELECT count(*) FROM candidate_workspace_artifact_revisions WHERE artifact_id = :artifact_id"
            ), {"artifact_id": target["artifact_id"]}) == 1


@pytest.mark.parametrize('operation', ['restore', 'view'])
def test_revision_action_http_is_cross_tenant_invisible(runtime_role_url, operation):
    tenant_a = f"tenant_restore_http_a_{uuid4().hex[:8]}"
    tenant_b = f"tenant_restore_http_b_{uuid4().hex[:8]}"
    script = textwrap.dedent(
        f"""
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from app.core.principal_context import PrincipalContext, with_principal
        from app.core.security import issue_access_token
        from app.main import app
        from app.services.candidate_workspace import workspace_service
        from app.services.org_directory import ensure_organization
        from app.repositories.runtime import session_repository
        from helpers import create_frozen_session

        tenant_a = {tenant_a!r}
        tenant_b = {tenant_b!r}
        candidate_id = "cand"
        client = TestClient(app)
        ensure_organization(tenant_a)
        ensure_organization(tenant_b)
        principal_a = PrincipalContext(
            tenant_id=tenant_a, user_id=candidate_id,
            actor_type="candidate_session", roles=("candidate",),
        )
        with with_principal(principal_a):
            session = create_frozen_session(
                tenant_id=tenant_a, candidate_id=candidate_id, status="active",
                policy={{"raw_content_opt_in": True, "assistant_mode": "assessment_ai_assisted",
                         "workspace_runtime": "candidate_workspace"}},
            )
            original = workspace_service.create_artifact(
                session_id=str(session.id), artifact_type="report", title="Memo",
                content="Before", created_by_actor="candidate",
                metadata={{"path": "outputs/memo.md"}},
            )
            current = workspace_service.append_revision(
                artifact_id=original["artifact_id"], base_revision_id=original["latest_revision_id"],
                content="Current", created_by_actor="system",
            )
            history = workspace_service.list_revisions(original["artifact_id"])
            events = session_repository.list_events(session.id)
        token = issue_access_token(role="candidate", user_id=candidate_id, tenant_id=tenant_b).access_token
        action = {operation!r}
        principal_b = PrincipalContext(
            tenant_id=tenant_b, user_id=candidate_id,
            actor_type="candidate_session", roles=("candidate",),
        )
        target_session_id = session.id
        if action == "view":
            with with_principal(principal_b):
                own_session = create_frozen_session(
                    tenant_id=tenant_b, candidate_id=candidate_id, status="active",
                    policy={{"raw_content_opt_in": True, "assistant_mode": "assessment_ai_assisted",
                             "workspace_runtime": "candidate_workspace"}},
                )
                own_artifact = workspace_service.create_artifact(
                    session_id=str(own_session.id), artifact_type="report", title="Own memo",
                    content="Own content", created_by_actor="candidate", metadata={{"path": "outputs/own.md"}},
                )
                own_events = session_repository.list_events(own_session.id)
            target_session_id = own_session.id
        root = f"/v1/sessions/{{target_session_id}}/workspace/artifacts/{{original['artifact_id']}}"
        path = f"{{root}}/views" if action == "view" else f"{{root}}/revisions/{{original['latest_revision_id']}}/restore"
        body = {{"view_mode": "preview", "revision_id": original["latest_revision_id"]}} if action == "view" else {{
            "base_revision_id": current["latest_revision_id"],
            "base_content_hash": current["latest_revision"]["content_hash"],
            "client_save_id": str(uuid4()),
        }}
        response = client.post(
            path,
            headers={{"Authorization": f"Bearer {{token}}"}},
            json=body,
        )
        assert response.status_code == 404, response.text
        with with_principal(principal_a):
            assert workspace_service.list_revisions(original["artifact_id"]) == history
            assert workspace_service.get_artifact(original["artifact_id"])["latest_revision_id"] == current["latest_revision_id"]
            assert session_repository.list_events(session.id) == events
        if action == "view":
            with with_principal(principal_b):
                assert session_repository.list_events(own_session.id) == own_events
            response = client.post(
                f"/v1/sessions/{{own_session.id}}/workspace/artifacts/{{own_artifact['artifact_id']}}/views",
                headers={{"Authorization": f"Bearer {{token}}"}},
                json={{"view_mode": "preview", "revision_id": own_artifact["latest_revision_id"]}},
            )
            assert response.status_code == 204, response.text
            with with_principal(principal_b):
                after = session_repository.list_events(own_session.id)
            assert after[:-1] == own_events
            assert len(after) == len(own_events) + 1
            assert after[-1]["event_type"] == "workspace_artifact_viewed"
            assert after[-1]["payload"]["artifact_id"] == own_artifact["artifact_id"]
            assert after[-1]["payload"]["revision_id"] == own_artifact["latest_revision_id"]
        """
    )
    env = os.environ.copy()
    env.update({
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_MODEL_PROVIDER": "smoke",
        "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
        "AIW_LITELLM_API_KEY": "sk-tenancy-test",
        "PYTHONPATH": os.pathsep.join(part for part in (
            "apps/api", "apps/api/tests", env.get("PYTHONPATH", ""),
        ) if part),
    })
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True,
        cwd=os.getcwd(), env=env, check=False,
    )
    assert result.returncode == 0, (
        f"{operation} PostgreSQL isolation subprocess failed\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def _seed_revision(
    owner_engine: Engine,
    *,
    tenant_id: str,
    session_id: str,
) -> dict[str, object]:
    artifact_id = str(uuid4())
    revision_id = str(uuid4())
    created_at = datetime.now(timezone.utc)
    expected = {
        "revision_id": revision_id,
        "tenant_id": tenant_id,
        "session_id": session_id,
        "artifact_id": artifact_id,
        "parent_revision_id": None,
        "revision_number": 7,
        "content_hash": "b" * 64,
        "created_by_actor": "candidate",
        "created_by_subject": "candidate-retention",
        "creation_reason": "candidate_save",
        "client_save_id": str(uuid4()),
        "created_at": created_at,
    }
    factory = _factory(owner_engine)
    with with_principal(
        PrincipalContext(
            tenant_id=tenant_id,
            user_id="seed",
            actor_type="staff",
            roles=(),
        )
    ):
        with factory() as db:
            db.execute(
                text(
                    """
                    INSERT INTO candidate_workspace_artifacts (
                        artifact_id, tenant_id, session_id, artifact_type,
                        title, status, latest_revision_id, created_by_actor,
                        created_at, updated_at
                    ) VALUES (
                        :artifact_id, :tenant_id, :session_id, 'document',
                        'candidate-memo.md', 'candidate_owned', NULL, 'candidate',
                        :created_at, :created_at
                    )
                    """
                ),
                expected,
            )
            db.execute(
                text(
                    """
                    INSERT INTO candidate_workspace_artifact_revisions (
                        revision_id, tenant_id, session_id, artifact_id,
                        parent_revision_id, revision_number, content, content_hash,
                        metadata, created_by_actor, created_by_subject,
                        creation_reason, client_save_id, created_at
                    ) VALUES (
                        :revision_id, :tenant_id, :session_id, :artifact_id,
                        :parent_revision_id, :revision_number, CAST(:content AS JSON),
                        :content_hash, '{}'::json, :created_by_actor,
                        :created_by_subject, :creation_reason, :client_save_id,
                        :created_at
                    )
                    """
                ),
                {**expected, "content": json.dumps("sensitive revision body")},
            )
            db.execute(
                text(
                    "UPDATE candidate_workspace_artifacts "
                    "SET latest_revision_id = :revision_id "
                    "WHERE artifact_id = :artifact_id"
                ),
                expected,
            )
            db.commit()
    return expected


def test_runtime_revision_mutation_is_denied_but_retention_preserves_lineage(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    tenant_id = "tenant_revision_retention"
    session_id = _seed_session(owner_engine, tenant_id)
    expected = _seed_revision(
        owner_engine,
        tenant_id=tenant_id,
        session_id=session_id,
    )
    runtime_factory = _factory(runtime_engine)
    principal = PrincipalContext(
        tenant_id=tenant_id,
        user_id="retention-worker",
        actor_type="worker",
        roles=("worker",),
    )

    with with_principal(principal):
        with runtime_factory() as db:
            with pytest.raises(ProgrammingError, match="permission denied"):
                db.execute(
                    text(
                        "UPDATE candidate_workspace_artifact_revisions "
                        "SET content = NULL WHERE revision_id = :revision_id"
                    ),
                    expected,
                )
                db.commit()

    with with_principal(principal):
        with runtime_factory() as db:
            with pytest.raises(ProgrammingError, match="permission denied"):
                db.execute(
                    text(
                        "DELETE FROM candidate_workspace_artifact_revisions "
                        "WHERE revision_id = :revision_id"
                    ),
                    expected,
                )
                db.commit()

    with with_principal(principal):
        with runtime_factory() as db:
            with pytest.raises(ProgrammingError, match="retention has not expired"):
                db.execute(
                    text(
                        "SELECT purge_candidate_workspace_revision_content("
                        ":tenant_id, :session_id)"
                    ),
                    expected,
                )
                db.commit()

    expired_created_at = datetime.now(timezone.utc) - timedelta(days=2)
    owner_factory = _factory(owner_engine)
    with with_principal(
        PrincipalContext(
            tenant_id=tenant_id,
            user_id="retention-policy",
            actor_type="staff",
            roles=(),
        )
    ):
        with owner_factory() as db:
            db.execute(
                text(
                    "UPDATE sessions SET created_at = :created_at, policy = :policy "
                    "WHERE tenant_id = :tenant_id AND id = :session_id"
                ),
                {
                    **expected,
                    "created_at": expired_created_at,
                    "policy": json.dumps(
                        {
                            "raw_content_opt_in": True,
                            "retention_ttl_days": 1,
                        }
                    ),
                },
            )
            db.commit()

    # Baseline from the database clock: content_purged_at is set server-side,
    # and the client clock can lag it by microseconds.
    with with_principal(principal):
        with runtime_factory() as db:
            purge_started_at = db.execute(text("SELECT now()")).scalar_one()
            purged = db.execute(
                text(
                    "SELECT purge_candidate_workspace_revision_content("
                    ":tenant_id, :session_id)"
                ),
                expected,
            ).scalar_one()
            db.commit()
    assert purged == 1

    with with_principal(
        PrincipalContext(
            tenant_id=tenant_id,
            user_id="verify",
            actor_type="staff",
            roles=(),
        )
    ):
        with owner_factory() as db:
            row = db.execute(
                text(
                    "SELECT * FROM candidate_workspace_artifact_revisions "
                    "WHERE revision_id = :revision_id"
                ),
                expected,
            ).mappings().one()

    assert row["content"] is None
    assert row["content_purged_at"] >= purge_started_at
    for field, value in expected.items():
        if field != "created_at":
            assert row[field] == value
    assert row["created_at"] == expected["created_at"]


def test_revision_retention_function_rejects_cross_tenant_target(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    target_tenant = "tenant_revision_target"
    session_id = _seed_session(owner_engine, target_tenant)
    _seed_revision(
        owner_engine,
        tenant_id=target_tenant,
        session_id=session_id,
    )

    with with_principal(
        PrincipalContext(
            tenant_id="tenant_revision_attacker",
            user_id="retention-worker",
            actor_type="worker",
            roles=("worker",),
        )
    ):
        with _factory(runtime_engine)() as db:
            with pytest.raises(ProgrammingError, match="tenant context"):
                db.execute(
                    text(
                        "SELECT purge_candidate_workspace_revision_content("
                        ":tenant_id, :session_id)"
                    ),
                    {
                        "tenant_id": target_tenant,
                        "session_id": session_id,
                    },
                )
                db.commit()


def test_candidate_save_rejects_cross_tenant_and_cross_session_artifacts(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    target_tenant = "tenant_candidate_save_target"
    target_session = _seed_session(owner_engine, target_tenant)
    target_revision = _seed_revision(
        owner_engine,
        tenant_id=target_tenant,
        session_id=target_session,
    )
    sibling_session = _seed_session(owner_engine, target_tenant)
    sibling_revision = _seed_revision(
        owner_engine,
        tenant_id=target_tenant,
        session_id=sibling_session,
    )
    owner_factory = _factory(owner_engine)
    with with_principal(
        PrincipalContext(
            tenant_id=target_tenant,
            user_id="seed",
            actor_type="staff",
            roles=(),
        )
    ):
        with owner_factory() as db:
            db.execute(
                text(
                    "UPDATE sessions SET policy = :policy "
                    "WHERE tenant_id = :tenant_id AND id IN (:target, :sibling)"
                ),
                {
                    "tenant_id": target_tenant,
                    "target": target_session,
                    "sibling": sibling_session,
                    "policy": json.dumps(
                        {"direct_edit_capability_version": "1.0"}
                    ),
                },
            )
            db.commit()

    runtime_factory = _factory(runtime_engine)
    runtime_store = SQLStore(
        session_factory=runtime_factory,
        tenant_session_factory=runtime_factory,
    )

    attacker = PrincipalContext(
        tenant_id="tenant_candidate_save_attacker",
        user_id="cand",
        actor_type="candidate_session",
        roles=("candidate",),
    )
    with with_principal(attacker):
        with pytest.raises(CandidateWorkspaceSaveError, match="session_not_found"):
            runtime_store.save_candidate_workspace_revision(
                tenant_id=attacker.tenant_id,
                session_id=target_session,
                candidate_id=attacker.user_id,
                artifact_id=str(target_revision["artifact_id"]),
                base_revision_id=str(target_revision["revision_id"]),
                base_content_hash=str(target_revision["content_hash"]),
                content="cross-tenant write",
                client_save_id=str(uuid4()),
            )

    candidate = PrincipalContext(
        tenant_id=target_tenant,
        user_id="cand",
        actor_type="candidate_session",
        roles=("candidate",),
    )
    with with_principal(candidate):
        with pytest.raises(CandidateWorkspaceSaveError, match="artifact_not_found"):
            runtime_store.save_candidate_workspace_revision(
                tenant_id=target_tenant,
                session_id=target_session,
                candidate_id=candidate.user_id,
                artifact_id=str(sibling_revision["artifact_id"]),
                base_revision_id=str(sibling_revision["revision_id"]),
                base_content_hash=str(sibling_revision["content_hash"]),
                content="cross-session write",
                client_save_id=str(uuid4()),
            )


def test_candidate_save_and_submit_serialize_on_the_session_lock(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    tenant_id = "tenant_candidate_save_submit"
    session_id = _seed_session(owner_engine, tenant_id)
    expected = _seed_revision(
        owner_engine,
        tenant_id=tenant_id,
        session_id=session_id,
    )
    owner_factory = _factory(owner_engine)
    with with_principal(
        PrincipalContext(
            tenant_id=tenant_id,
            user_id="seed",
            actor_type="staff",
            roles=(),
        )
    ):
        with owner_factory() as db:
            db.execute(
                text(
                    "UPDATE sessions SET "
                    "policy = :policy, instrument_snapshot = :instrument "
                    "WHERE id = :session_id"
                ),
                {
                    "session_id": session_id,
                    "policy": json.dumps(
                        {"direct_edit_capability_version": "1.0"}
                    ),
                    "instrument": json.dumps({"task": "race-test"}),
                },
            )
            db.commit()

    runtime_factory = _factory(runtime_engine)
    runtime_store = SQLStore(
        session_factory=runtime_factory,
        tenant_session_factory=runtime_factory,
    )
    session_repository = SQLAlchemySessionRepository(runtime_store)
    candidate = PrincipalContext(
        tenant_id=tenant_id,
        user_id="cand",
        actor_type="candidate_session",
        roles=("candidate",),
    )

    def save_revision() -> tuple[str, str]:
        with with_principal(candidate):
            try:
                runtime_store.save_candidate_workspace_revision(
                    tenant_id=tenant_id,
                    session_id=session_id,
                    candidate_id="cand",
                    artifact_id=str(expected["artifact_id"]),
                    base_revision_id=str(expected["revision_id"]),
                    base_content_hash=str(expected["content_hash"]),
                    content="candidate save racing with submit",
                    client_save_id=str(uuid4()),
                )
            except CandidateWorkspaceSaveError as exc:
                return "save_rejected", exc.code
        return "save_committed", ""

    def submit_session() -> tuple[str, str]:
        with with_principal(candidate):
            transition = session_repository.submit(
                UUID(session_id),
                tenant_id=tenant_id,
                from_statuses=frozenset({"active"}),
                values={"submit_source": "participant"},
                expected_artifact_revisions={
                    str(expected["artifact_id"]): str(expected["revision_id"])
                },
            )
        if transition.revision_changed:
            return "submit_rejected", "workspace_revision_changed_during_submit"
        return "submit_committed" if transition.applied else "submit_refused", ""

    with ThreadPoolExecutor(max_workers=2) as pool:
        save_result = pool.submit(save_revision)
        submit_result = pool.submit(submit_session)
        outcomes = {save_result.result(), submit_result.result()}

    assert outcomes in (
        {
            ("save_committed", ""),
            ("submit_rejected", "workspace_revision_changed_during_submit"),
        },
        {
            ("save_rejected", "candidate_workspace_mutation_closed"),
            ("submit_committed", ""),
        },
    )

    with with_principal(
        PrincipalContext(
            tenant_id=tenant_id,
            user_id="verify",
            actor_type="staff",
            roles=(),
        )
    ):
        with owner_factory() as db:
            final = db.execute(
                text(
                    "SELECT s.status, a.latest_revision_id, "
                    "(SELECT count(*) FROM candidate_workspace_artifact_revisions r "
                    " WHERE r.artifact_id = a.artifact_id) AS revision_count "
                    "FROM sessions s JOIN candidate_workspace_artifacts a "
                    "ON a.session_id = s.id AND a.tenant_id = s.tenant_id "
                    "WHERE s.id = :session_id AND a.artifact_id = :artifact_id"
                ),
                expected,
            ).one()

    if ("submit_committed", "") in outcomes:
        assert final.status == "submitted"
        assert final.latest_revision_id == expected["revision_id"]
        assert final.revision_count == 1
    else:
        assert final.status == "active"
        assert final.latest_revision_id != expected["revision_id"]
        assert final.revision_count == 2
