from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "apps" / "api" / "scripts" / "import_authored_assessment.py"


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "import_authored_assessment_test",
        SCRIPT,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_import_authored_assessment_mints_then_curates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    module = _load_script()
    manifest_path = tmp_path / "manifest.yaml"
    manifest_path.write_text("generation_mode: authored\n", encoding="utf-8")
    materials_dir = tmp_path / "materials"
    materials_dir.mkdir()
    client = object()
    calls: list[tuple[str, object]] = []

    monkeypatch.setattr(
        module,
        "load_manifest",
        lambda path: {
            "generation_mode": "authored",
            "materials_dir": "materials",
        },
    )

    def _mint(**kwargs):
        calls.append(("mint", kwargs))
        return {
            "task_family_id": "family-1",
            "validator_report": {"valid": False},
        }

    def _curate(**kwargs):
        calls.append(("curate", kwargs))
        return {
            "task_family_id": "family-1",
            "source_packs": [{"attempt_key": "attempt_1"}],
            "validator_report": {"valid": True},
        }

    monkeypatch.setattr(module, "mint_variant", _mint)
    monkeypatch.setattr(module, "curate_family", _curate)

    result = module.import_authored_assessment(
        manifest_path=manifest_path,
        client=client,
        poll_deadline_seconds=1200.0,
        poll_interval=1.0,
        idempotency_suffix="retry-1",
        review_note="Reviewed normalized source package.",
    )

    assert [name for name, _kwargs in calls] == ["mint", "curate"]
    assert calls[0][1] == {
        "manifest_path": manifest_path,
        "client": client,
        "poll_deadline_seconds": 1200.0,
        "poll_interval": 1.0,
        "idempotency_suffix": "retry-1",
    }
    assert calls[1][1] == {
        "family_id": "family-1",
        "materials_dir": materials_dir,
        "client": client,
        "review_note": "Reviewed normalized source package.",
    }
    assert result["task_family_id"] == "family-1"
    assert result["mint_validator_report"] == {"valid": False}
    assert result["validator_report"] == {"valid": True}
    assert result["publish_status"] == "not_published"
    assert result["next_step"] == "human_review"


def test_import_authored_assessment_rejects_model_manifest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    module = _load_script()
    manifest_path = tmp_path / "manifest.yaml"
    manifest_path.write_text("generation_mode: model\n", encoding="utf-8")
    monkeypatch.setattr(
        module,
        "load_manifest",
        lambda path: {
            "generation_mode": "model",
            "materials_dir": "materials",
        },
    )

    with pytest.raises(
        ValueError,
        match="import-authored-assessment requires generation_mode: authored",
    ):
        module.import_authored_assessment(
            manifest_path=manifest_path,
            client=object(),
            poll_deadline_seconds=1200.0,
            poll_interval=1.0,
            idempotency_suffix=None,
            review_note="Reviewed normalized source package.",
        )
