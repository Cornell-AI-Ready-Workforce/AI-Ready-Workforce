"""The apps/api surface: names, signatures, and a run without the legacy cross-checks."""

import dataclasses
import inspect
import sys
from pathlib import Path

from test_engine_package import package_copy, run_package, score_inputs
from test_engine_packet import A1, A2

from aiw_scoring import engine_api

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "scripts"))

# L496 copies the engine closure as is: no polars and no manifest writer in it.
LAB = ("polars", "reference_manifest_io", "reference_manifest", "equivalence_manifest")
FIELDS = dict(
    CardsPayload=("version", "cards", "top_tip"),
    ResolvedBinding=(
        "binding_id",
        "scenario_id",
        "binding_sha256",
        "facts_sha256",
        "binding",
        "rubric",
        "facts",
    ),
    Response=("status", "body", "headers"),
    SessionRecords=(
        "session_id",
        "task",
        "person_key",
        "sessions",
        "events",
        "workspace_messages",
        "artifacts",
        "artifact_revisions",
        "changesets",
        "workspace_context_items",
    ),
    SessionScore=(
        "session_id",
        "task",
        "packet",
        "context",
        "runs",
        "cells",
        "levels",
        "tier_source",
        "facts",
    ),
    Task1Context=(
        "session_record", "feedback_chat_messages", "trace", "seed_revisions", "provenance"
    ),
    TransportError=("name", "timeout", "certificate"),
)
SIGNATURES = dict(
    read_json="(raw)",
    effective_sha256="(facts: collections.abc.Mapping) -> str",
    recovery_day_v2_pins="() -> dict[str, str]",
    render_prompt="(rules: str, data, task: str) -> str",
    card_assets_digest="() -> str",
    checkpoint_digest="(value: object) -> str",
    project_dimension="(dimension: str, cell: dict, *, rubric, prepared, facts) -> dict",
    restore_dimension="(dimension: str, value: dict, *, rubric, prepared, facts) -> dict",
    check_facts="(rubric, task: int, facts: collections.abc.Mapping, "
    "overlay: collections.abc.Mapping) -> dict",
    compile_unit="(files: collections.abc.Mapping[str, str], rubric: str, binding: str, "
    "dimensions: collections.abc.Collection[str] | None = None) -> "
    "aiw_scoring.binding_resolution.ResolvedBinding",
    entry_sha256="(entry: collections.abc.Mapping) -> str",
    facts_overlay="(binding) -> dict",
    final_reads="(records: aiw_scoring.engine_packet.SessionRecords, *, "
    "facts: collections.abc.Mapping, rubric) -> dict[str, list[str]]",
    item_names="(rubric) -> dict[str, frozenset[str]]",
    judged_item_titles="(spec) -> dict[str, str]",
    label_lists="(labels: collections.abc.Mapping[str, str]) -> dict[str, str]",
    library_choice_for="(resolved) -> dict",
    load_package_binding="(path, *, outside_pins)",
    load_package_rubric="(name, *, outside_pins, binding=None)",
    prepare_session="(records: aiw_scoring.engine_packet.SessionRecords, *, rubric, "
    "effective: collections.abc.Mapping, dimension_order: collections.abc.Sequence[str], "
    "task1: aiw_scoring.engine_packet.Task1Context | None = None) "
    "-> aiw_scoring.engine_score.PreparedSession",
    resolve_binding="(binding_id: str, *, binding_sha256: str, facts_sha256: str) -> "
    "aiw_scoring.binding_resolution.ResolvedBinding",
    score_session="(records: aiw_scoring.engine_packet.SessionRecords, *, "
    "facts: collections.abc.Mapping, rubric, scenario_id: str, "
    "transport: aiw_scoring.engine_runner.Transport, model: str, reasoning_effort: str, "
    "dimension_order: collections.abc.Sequence[str], "
    "task1: aiw_scoring.engine_packet.Task1Context | None = None, "
    "sleep: collections.abc.Callable[[float], object], "
    "jitter: collections.abc.Callable[[float, float], float] | Literal['low'] | None = None, "
    "jitter_seed: int | str | None = None, "
    "budget: collections.abc.Mapping[str, aiw_scoring.step_scorer_retry.AttemptBudget] "
    "| None, control: aiw_scoring.step_scorer_control.RunControl | None, "
    "max_workers: int = 4, "
    "observe_call: collections.abc.Callable[[str, str, str], None] | None = None, "
    "prepared: aiw_scoring.engine_score.PreparedSession | None = None, "
    "dimensions: collections.abc.Collection[str] = "
    "('description', 'delegation', 'discernment', 'diligence'), "
    "restored: collections.abc.Mapping[str, dict] | None = None, "
    "on_validated: collections.abc.Callable[[str, dict], None] | None = None) "
    "-> aiw_scoring.engine_score.SessionScore",
    session_dimension_order="(session_id: str) -> tuple[str, ...]",
    source_title="(title: str) -> str",
    session_entry="(session_id: str, task: int, *, order_rule: str, "
    "dimension_order: collections.abc.Sequence[str], packet_sha256: str, "
    "cells: collections.abc.Mapping[str, collections.abc.Mapping], "
    "names: collections.abc.Mapping[str, frozenset[str]], "
    "dimensions: collections.abc.Iterable[str] = "
    "('description', 'delegation', 'discernment', 'diligence')) -> dict",
    step_questions="() -> dict[str, str]",
    step_tiers="(rubric) -> dict[str, tuple[str, str]]",
    unit_pins="(resolved: aiw_scoring.binding_resolution.ResolvedBinding) -> dict[str, str]",
    unit_sha256="(unit: collections.abc.Mapping[str, object]) -> str",
    validate_derivation_facts="(spec, facts)",
    version_pins="() -> dict[str, str]",
    write_cards="(session: aiw_scoring.engine_score.SessionScore, *, rubric, "
    "facts: collections.abc.Mapping, evidence: collections.abc.Mapping, "
    "step_questions: collections.abc.Mapping[str, str], "
    "transport: aiw_scoring.engine_runner.Transport, model: str, reasoning_effort: str, "
    "writing_standard: str, card_rewrite_request: str, "
    "sleep: collections.abc.Callable[[float], object], "
    "jitter: collections.abc.Callable[[float, float], float] | Literal['low'] | None = None, "
    "jitter_seed: int | str | None = None, max_workers: int = 4, "
    "record: collections.abc.Callable[[dict], object] | None = None, "
    "observe_call: collections.abc.Callable[[str, str, str], None] | None = None) "
    "-> aiw_scoring.cards_b.CardsPayload",
)
SEND = (
    "(self, body: bytes) -> "
    "aiw_scoring.engine_runner.Response | aiw_scoring.engine_runner.TransportError"
)


def test_the_surface_exports_exactly_the_pinned_names_and_signatures():
    errors = ("BindingResolutionError", "CardsError", "RubricError", "ScoreVersionRefusal")
    names = (*sorted(FIELDS), *errors, "ENGINE_RUBRICS", "LIBRARY_SNAPSHOT_PATH", "Transport",
             *sorted(SIGNATURES))
    assert engine_api.__all__ == tuple(sorted(names))
    assert sorted(name for name in vars(engine_api) if not name.startswith("_")) == sorted(names)
    for name, fields in FIELDS.items():
        cls = getattr(engine_api, name)
        assert cls.__dataclass_params__.frozen
        assert tuple(field.name for field in dataclasses.fields(cls)) == fields
    for name, signature in SIGNATURES.items():
        assert str(inspect.signature(getattr(engine_api, name))) == signature
    assert str(inspect.signature(engine_api.Transport.send)) == SEND
    assert all(getattr(engine_api, name).__mro__[1] is ValueError for name in errors)


def test_engine_api_scores_while_polars_and_the_manifest_writers_cannot_be_imported(tmp_path):
    inputs = score_inputs(tmp_path / "world")
    site = package_copy(tmp_path / "site")
    result = run_package(site, "score", inputs, blocked=LAB, cwd=tmp_path)
    assert result["loaded"] == result["importable"] == []
    reference = run_package(site, "score", inputs, cwd=tmp_path)
    for sid in (A1, A2):
        assert result[sid] == reference[sid]
        assert None not in result[sid]["levels"].values()


def sources(src, names):
    """copytree ignore: keep the folders and the .py files only."""
    return [name for name in names if not name.endswith(".py") and not Path(src, name).is_dir()]
