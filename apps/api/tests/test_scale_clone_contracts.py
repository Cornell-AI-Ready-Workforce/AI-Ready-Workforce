"""Cloned history retains product join keys and performs invariant discovery once."""

from datetime import timedelta
import random

import pytest
from sqlalchemy import Column, MetaData, String, Table, UniqueConstraint

from scale_clone_contract_fixture import assert_unique_copies, copied_rows, populated_templates
from scripts import scale_seed_clone as clone


def test_remapped_score_and_chat_job_keys_retain_product_correlations():
    from app.db.base import Base
    import app.models  # noqa: F401
    sid, score, reply, chat = [f"00000000-0000-4000-8000-{number:012d}" for number in range(1, 5)]
    common = dict(tenant_id="scale-0", status="completed", target_id=sid)
    templates = dict(sessions=[dict(id=sid, candidate_id="person")], job_runs=[
        dict(common, id=score, job_type="score", idempotency_scope="scale-0:score", idempotency_key=f"score-session-{sid}"),
        dict(common, id=chat, job_type="feedback_chat_reply", idempotency_scope="scale-0:feedback_chat_reply", idempotency_key=reply),
    ], feedback_chat_messages=[dict(id=reply, session_id=sid)])
    ids = clone.clone_ids(clone.identity_inputs(templates, list(Base.metadata.sorted_tables), set()),
                          tenant="scale-0", number=1, rng=random.Random(406))
    copied = clone.clone_rows(templates, ids, age=timedelta(days=30))
    assert copied["job_runs"][0]["idempotency_key"] == "score-session-" + copied["sessions"][0]["id"]
    assert copied["job_runs"][1]["idempotency_key"] == copied["feedback_chat_messages"][0]["id"]


def test_clone_discovers_invariant_identities_once(monkeypatch):
    from app.db.base import Base
    import app.models  # noqa: F401
    tables = list(Base.metadata.sorted_tables)
    templates = populated_templates(tables)
    original, calls = clone.identity_inputs, []

    def discover(*args):
        calls.append(1)
        return original(*args)

    monkeypatch.setattr(clone, "identity_inputs", discover)
    copied = copied_rows(monkeypatch, tables, templates, count=4)
    assert len(copied["sessions"]) == 3 and calls == [1]


def test_unique_probe_detects_an_unhandled_idempotency_key(monkeypatch):
    from app.db.base import Base
    import app.models  # noqa: F401
    tables = list(Base.metadata.sorted_tables)
    templates = populated_templates(tables)
    extra = Table("unhandled_history", MetaData(), Column("id", String, primary_key=True),
                  Column("tenant_id", String), Column("idempotency_key", String),
                  UniqueConstraint("tenant_id", "idempotency_key"))
    tables.append(extra)
    templates[extra.name] = [dict(id="opaque-id", tenant_id="scale-0", idempotency_key="fixed-request")]
    copied = copied_rows(monkeypatch, tables, templates)
    with pytest.raises(AssertionError, match="unhandled_history"):
        assert_unique_copies(tables, templates, copied)
