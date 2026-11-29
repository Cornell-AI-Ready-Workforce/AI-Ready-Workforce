"""Database-free regression checks for synthetic clone identities and job occupancy."""

from datetime import datetime, timedelta, timezone
import random

import pytest

from scripts.scale_seed_clone import CATALOG_TABLES, HISTORY_TABLES, clone_ids, clone_rows, cohort_id, identity_inputs

OLD, NEW = "00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"


def job(status="completed"):
    return dict(id=OLD, tenant_id="scale-0", job_type="generate", status=status,
                idempotency_scope="scale-0:generate", idempotency_key="mint-" + "a" * 64,
                lease_owner=None, lease_expires_at=None)


def test_cloned_generate_job_namespaces_retry_identity_and_keeps_terminal_state():
    original = job()
    [copied] = clone_rows({"job_runs": [original]}, {OLD: NEW}, age=timedelta(days=30))["job_runs"]
    assert copied["id"] == NEW and copied["status"] == original["status"]
    assert copied["idempotency_scope"] == original["idempotency_scope"]
    assert copied["idempotency_key"].startswith("scale-history-") and len(copied["idempotency_key"]) <= 255
    assert original["idempotency_key"] == "mint-" + "a" * 64


def test_cloned_job_keys_are_unique_and_unkeyed_jobs_stay_unkeyed():
    keyed = job()
    unkeyed = {**job(), "id": NEW, "idempotency_scope": None, "idempotency_key": None}
    copies = [clone_rows({"job_runs": [keyed, unkeyed]}, {OLD: value}, age=timedelta(days=30))["job_runs"]
              for value in (NEW, "00000000-0000-4000-8000-000000000003")]
    assert len({keyed["idempotency_key"], *(rows[0]["idempotency_key"] for rows in copies)}) == 3
    assert all(rows[1]["idempotency_key"] is None and rows[1]["idempotency_scope"] is None for rows in copies)


@pytest.mark.parametrize("status", ["pending", "retrying", "running"])
def test_cloning_nonterminal_work_is_refused(status):
    with pytest.raises(ValueError, match="^scale_clone_nonterminal_job$"):
        clone_rows({"job_runs": [job(status)]}, {OLD: NEW}, age=timedelta(days=30))


def test_cache_keys_change_even_without_uuid_values():
    original = dict(scope="scale-0:read", key="a" * 64, payload={"session_id": OLD})
    copies = [clone_rows({"idempotency_cache": [original]}, {OLD: new}, age=timedelta(days=30))
              ["idempotency_cache"][0] for new in (NEW, "00000000-0000-4000-8000-000000000003")]
    assert len({original["key"], *(row["key"] for row in copies)}) == 3
    assert all(row["scope"] == original["scope"] for row in copies)


def test_clone_ids_remap_all_session_cohorts_and_keep_catalog_references():
    from app.db.base import Base
    import app.models  # noqa: F401
    catalog = "00000000-0000-4000-8000-000000000099"
    templates = {"sessions": [dict(id=OLD, candidate_id="person", task_family_id=catalog),
                               dict(id=NEW, candidate_id="person", task_family_id=catalog)],
                 "job_runs": [job()]}
    ids = clone_ids(identity_inputs(templates, list(Base.metadata.sorted_tables), {catalog, OLD}),
                    tenant="scale-0", number=1, rng=random.Random(406))
    # A catalog reference to a growing job must not pin that job's primary key.
    assert ids[OLD] != OLD and catalog not in ids
    for person in ("person", OLD, NEW):
        assert ids[cohort_id("scale-0", person)] == cohort_id("scale-0", ids[person])


def test_non_uuid_primary_keys_and_child_references_change_together():
    from app.db.base import Base
    import app.models  # noqa: F401
    templates = {"sessions": [dict(id="session-template", candidate_id="person")],
                 "job_runs": [{**job(), "id": "mint-job"}],
                 "job_attempts": [dict(id="attempt", job_id="mint-job")],
                 "candidate_workspace_tool_invocations": [dict(invocation_id="invocation", assistant_turn_id="turn")]}
    ids = clone_ids(identity_inputs(templates, list(Base.metadata.sorted_tables), set()),
                    tenant="scale-0", number=1, rng=random.Random(406))
    copied = clone_rows(templates, ids, age=timedelta(days=30))
    assert copied["job_attempts"][0]["job_id"] == copied["job_runs"][0]["id"] != "mint-job"
    assert copied["sessions"][0]["id"] != "session-template"
    assert copied["candidate_workspace_tool_invocations"][0]["assistant_turn_id"] != "turn"


def test_catalog_reviewer_and_model_identity_are_retained():
    from app.db.base import Base
    import app.models  # noqa: F401
    templates = {"sessions": [dict(id=OLD, candidate_id="person")],
                 "submission_reviews": [dict(id=NEW, session_id=OLD, reviewer_id="scale-owner")],
                 "score_results": [dict(id=OLD, model_id="smoke-evaluator-v1")]}
    ids = clone_ids(identity_inputs(templates, list(Base.metadata.sorted_tables), {"scale-owner"}),
                    tenant="scale-0", number=1, rng=random.Random(406))
    copied = clone_rows(templates, ids, age=timedelta(days=30))
    assert copied["submission_reviews"][0]["reviewer_id"] == "scale-owner"
    assert copied["score_results"][0]["model_id"] == "smoke-evaluator-v1"


def test_clone_preserves_nulls_checks_and_template_data():
    now = datetime.now(timezone.utc)
    original = dict(revision_id=OLD, parent_revision_id=None, format="output_html_v1", created_at=now,
                    creation_reason="candidate_save", created_by_actor="candidate", created_by_subject="person",
                    client_save_id=OLD, created_from_changeset_id=None)
    copied = clone_rows({"candidate_workspace_artifact_revisions": [original]}, {OLD: NEW},
                        age=timedelta(days=30))["candidate_workspace_artifact_revisions"][0]
    assert copied["created_at"] == now - timedelta(days=30) and original["created_at"] == now
    assert copied["format"] == "output_html_v1" and copied["parent_revision_id"] is None
    assert copied["created_from_changeset_id"] is None and copied["client_save_id"] == NEW


def test_clone_table_inventory_covers_current_models():
    from app.db.base import Base
    import app.models  # noqa: F401
    eligible = {table.name for table in Base.metadata.tables.values() if "tenant_id" in table.c
                or "cohort_id" in table.c or table.name in {"idempotency_cache", "analytics_delivery_events"}}
    assert not CATALOG_TABLES & HISTORY_TABLES
    assert eligible - CATALOG_TABLES == HISTORY_TABLES
    assert {"scenario_revisions", "scenario_copies", "task_quality_signals", "generator_idempotency_ledger",
            "admin_policies", "tenant_databases", "staff_setup_tokens"} <= CATALOG_TABLES


def test_every_history_unique_key_has_a_remapped_component(monkeypatch):
    from app.db.base import Base
    import app.models  # noqa: F401
    from scale_clone_contract_fixture import assert_unique_copies, copied_rows, populated_templates
    tables = list(Base.metadata.sorted_tables)
    templates = populated_templates(tables)
    copied = copied_rows(monkeypatch, tables, templates)
    assert_unique_copies(tables, templates, copied)


def test_synthetic_pack_passes_current_bundle_validation(monkeypatch, tmp_path):
    import os
    monkeypatch.setenv("AIW_DATABASE_URL", os.environ.get(
        "AIW_DATABASE_URL", "postgresql+psycopg://synthetic:synthetic@localhost:1/synthetic"))
    monkeypatch.setenv("LITELLM_MODE", "PRODUCTION")
    from app.core.security import UserContext
    from app.services.scenario_bundle_builder import build_scenario_content
    from app.services.scenario_bundle_rules import digest
    from scale_seed_fixture import synthetic_bundle, synthetic_manifest
    from scripts.aiw_ops_lib.scenario_bundles import read_folder
    bundle = synthetic_bundle()
    built = build_scenario_content(bundle, user=UserContext(role="staff", user_id="staff",
        organization_id="tenant_a", org_slug="tenant-a"), version=1, bundle_digest=digest(bundle),
        refuse_unknown_flow_keys=True)
    assert built is not None
    manifest = synthetic_manifest(tmp_path / "pack")
    assert read_folder(manifest.parent) == bundle
    assert bundle["manifest"]["flow_config"]["scoring_protocol"] == "steps_v1"
    assert bundle["scoring"]["version_label"] == "recovery_day_v3"
    assert bundle["scoring"]["rubric"] == "scenario/study1-draft15.json"


def test_copy_failure_does_not_echo_history_content(monkeypatch):
    from unittest.mock import MagicMock
    from psycopg.errors import CheckViolation
    from app.db.base import Base
    import app.models  # noqa: F401
    from scripts import scale_seed_clone
    fake = MagicMock()
    connection = fake.begin.return_value.__enter__.return_value
    cursor = connection.connection.driver_connection.cursor.return_value.__enter__.return_value
    writer = cursor.copy.return_value.__enter__.return_value
    writer.write_row.side_effect = CheckViolation("SENSITIVE HISTORY PAYLOAD")
    monkeypatch.setattr(scale_seed_clone, "rebase_audit", lambda *_args: "GENESIS")
    with pytest.raises(RuntimeError, match="^scale_clone_copy_failed:sessions:23514$") as error:
        scale_seed_clone.clone_history(fake, list(Base.metadata.sorted_tables),
            {"sessions": [dict(id=OLD, candidate_id="person")]}, set(),
            tenant="scale-0", count=2, rng=random.Random(406))
    assert "SENSITIVE" not in str(error.value) and error.value.__suppress_context__
