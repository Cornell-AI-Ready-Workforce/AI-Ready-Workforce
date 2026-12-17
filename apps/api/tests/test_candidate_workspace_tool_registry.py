from __future__ import annotations

import json
from dataclasses import dataclass

import pytest

from app.core.config import get_settings
from app.providers.model_catalog import SUPPORTED_MODEL_IDS
from app.providers.workspace_turn_messages import _workspace_tool_wire
from app.services.candidate_workspace_tool_registry import (
    CandidateWorkspaceToolRegistryError,
    UnsupportedCandidateWorkspaceToolModelError,
    tool_definitions_for_names,
    tool_definitions_for_provider,
)


def _set_executor_backend(monkeypatch: pytest.MonkeyPatch, backend: str) -> None:
    # Patch the cached Settings instance in place: rebuilding it via
    # cache_clear would re-read the litellm-contaminated process env and
    # flip unrelated defaults (see litellm dotenv gotcha).
    monkeypatch.setenv("AIW_SESSION_EXECUTOR_BACKEND", backend)
    monkeypatch.setattr(get_settings(), "session_executor_backend", backend)


@pytest.fixture(autouse=True)
def _docker_executor_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    # The full registry contract (shell included) is the docker-backend
    # contract; suite-wide conftest runs local_subprocess, which cannot
    # execute shell and therefore must not offer it.
    _set_executor_backend(monkeypatch, "docker")


@dataclass(frozen=True)
class _Provider:
    model: str


def _tool_names(model: str) -> tuple[str, ...]:
    return tuple(
        definition.name
        for definition in tool_definitions_for_provider(_Provider(model=model))
    )


def _tool_definition(model: str, tool_name: str):
    return next(
        definition
        for definition in tool_definitions_for_provider(_Provider(model=model))
        if definition.name == tool_name
    )



def _schema_contract(value):
    if isinstance(value, dict):
        return {key: _schema_contract(item) for key, item in value.items() if key != "description"}
    if isinstance(value, list):
        return [_schema_contract(item) for item in value]
    return value


def test_openai_codex_models_use_patch_and_the_smoke_model_also_writes() -> None:
    names = _tool_names("chatgpt/gpt-5.2")
    assert names[-1:] == ("patch",)
    assert "edit" not in names and "write" not in names
    # The smoke model creates files with write (H30) and edits with patch; real models keep their sets.
    smoke = tool_definitions_for_provider(_Provider(model="smoke-assistant-v1"))
    assert [definition.name for definition in smoke] == [*names[:-1], "patch", "write"]
    assert smoke[-1] == _tool_definition("gemini/gemini-3.7-flash", "write")


@pytest.mark.parametrize(
    "model_id",
    [
        "anthropic/claude-opus-4-6",
        "gemini/gemini-3.7-flash",
    ],
)
def test_anthropic_and_google_models_use_edit_write_mutation_interface(
    model_id: str,
) -> None:
    names = _tool_names(model_id)

    assert names[-2:] == ("edit", "write")
    assert "patch" not in names


def test_unknown_model_fails_closed_with_domain_error() -> None:
    with pytest.raises(
        UnsupportedCandidateWorkspaceToolModelError,
        match="candidate_workspace_tool_model_unsupported:unknown/model",
    ):
        _tool_names("unknown/model")


def test_patch_schema_matches_the_structured_change_compiler_contract() -> None:
    parameters = _schema_contract(_tool_definition("gpt-5.3-codex", "patch").parameters)

    assert parameters["required"] == ["summary", "rationale", "files"]
    file_schema = parameters["properties"]["files"]["items"]
    assert file_schema["required"] == ["path"]
    assert file_schema["oneOf"][0]["required"] == [
        "base_revision_id",
        "hunks",
    ]
    assert file_schema["properties"]["hunks"]["items"]["required"] == [
        "old_text",
        "new_text",
    ]






def test_edit_schema_matches_the_targeted_change_compiler_contract() -> None:
    parameters = _schema_contract(_tool_definition(
        "anthropic/claude-opus-4-6",
        "edit",
    ).parameters)

    assert parameters["required"] == ["summary", "rationale", "changes"]
    item_schema = parameters["properties"]["changes"]["items"]
    assert item_schema["required"] == [
        "path",
        "base_revision_id",
        "old_text",
        "new_text",
    ]
    assert "replace_all" in item_schema["properties"]


def test_generic_edits_and_writes_request_the_same_note() -> None:
    provider = _Provider(model="gemini/gemini-4-hydrogen")
    tools = {d.name: d.parameters for d in tool_definitions_for_provider(provider, assistant_persona="generic_v3")}
    for key in ("edit", "write"):
        spec = tools[key]
        assert "note" in spec["required"]
        assert spec["properties"]["note"]["minLength"] == 1
        assert spec["properties"]["note"] == tools["write"]["properties"]["note"]
    assert "note" not in _tool_definition(provider.model, "edit").parameters["properties"]
    assert "note" not in _tool_definition(provider.model, "write").parameters["required"]


@pytest.mark.parametrize("backend", ("disabled", "local_subprocess", "docker"))
@pytest.mark.parametrize(("model", "name"), [
    ("gemini/gemini-4-hydrogen", "write"),
    ("gemini/gemini-4-hydrogen", "edit"),
    ("gpt-5.3-codex", "patch"),
])
def test_generic_mutations_offer_staged_files_only_with_shell(backend, model, name, monkeypatch):
    _set_executor_backend(monkeypatch, backend)
    tools = tool_definitions_for_provider(_Provider(model), assistant_persona="generic_v3")
    wire = _workspace_tool_wire(next(tool for tool in tools if tool.name == name))
    params = wire["function"]["parameters"]
    legacy = _tool_definition(model, name).parameters
    assert "supersede_pending" in legacy["properties"]
    if name != "patch":
        assert "note" in params["required"]
    assert ("supersede_pending" in json.dumps(wire)) == (backend == "docker")
    if name == "edit":
        assert params["properties"]["changes"] == legacy["properties"]["changes"]
        return
    files = params["properties"]["files"]
    assert "staged_output_id" in legacy["properties"]["files"]["items"]["properties"]
    if backend == "docker":
        assert files == legacy["properties"]["files"]
        return
    assert "staged_output_id" not in json.dumps(wire)
    item = files["items"]
    assert "oneOf" not in item and item["additionalProperties"] is False
    if name == "write":
        assert set(item["required"]) == {"path", "content"}
        assert set(item["properties"]) == {"path", "content", "base_revision_id", "title", "artifact_type"}
    else:
        assert set(item["required"]) == set(item["properties"]) == {"path", "base_revision_id", "hunks"}


def test_write_schema_matches_the_full_content_change_compiler_contract() -> None:
    definition = _tool_definition(
        "anthropic/claude-opus-4-6",
        "write",
    )
    parameters = definition.parameters

    assert parameters["required"] == ["summary", "rationale", "files"]
    assert definition.description
    assert parameters["properties"]["note"]["type"] == "string"
    assert parameters["properties"]["note"]["maxLength"] == 2_000
    for field_name in ("summary", "rationale", "supersede_pending", "note"):
        assert parameters["properties"][field_name]["description"]
    file_schema = parameters["properties"]["files"]["items"]
    assert file_schema["required"] == ["path"]
    assert set(file_schema["properties"]) == {
        "path",
        "content",
        "staged_output_id",
        "base_revision_id",
        "artifact_type",
        "title",
    }
    assert file_schema["oneOf"] == [
        {
            "required": ["content"],
            "not": {"required": ["staged_output_id"]},
        },
        {
            "required": ["staged_output_id"],
            "not": {
                "anyOf": [
                    {"required": ["content"]},
                    {"required": ["base_revision_id"]},
                ]
            },
        },
    ]


@pytest.mark.parametrize(
    ("model_id", "tool_name", "collection_name"),
    (
        ("gpt-5.3-codex", "patch", "files"),
        ("anthropic/claude-opus-4-6", "edit", "changes"),
        ("anthropic/claude-opus-4-6", "write", "files"),
    ),
)
def test_mutation_tools_batch_multiple_artifacts_into_one_immediate_change(
    model_id: str,
    tool_name: str,
    collection_name: str,
) -> None:
    definition = _tool_definition(model_id, tool_name)
    collection = definition.parameters["properties"][collection_name]

    assert collection["minItems"] == 1
    assert collection["maxItems"] > 1
    assert definition.description
    assert "Apply" not in definition.description


def test_shell_schema_matches_the_bounded_executor_command_contract() -> None:
    parameters = _schema_contract(_tool_definition("gpt-5.3-codex", "shell").parameters)

    assert parameters["required"] == ["command"]
    assert parameters["properties"]["command"] == {
        "type": "string",
        "minLength": 1,
        "maxLength": 16_384,
    }


def test_patch_schema_can_promote_a_staged_shell_output() -> None:
    parameters = _schema_contract(_tool_definition("gpt-5.3-codex", "patch").parameters)
    file_schema = parameters["properties"]["files"]["items"]

    assert file_schema["required"] == ["path"]
    assert "staged_output_id" in file_schema["properties"]
    assert file_schema["oneOf"][1]["required"] == ["staged_output_id"]


def test_every_current_canonical_model_has_one_visible_mutation_interface() -> None:
    for model_id in SUPPORTED_MODEL_IDS:
        names = _tool_names(model_id)
        mutation_names = set(names) & {"patch", "edit", "write"}

        assert names[:5] == (
            "read",
            "glob",
            "grep",
            "question",
            "shell",
        )
        assert mutation_names in ({"patch"}, {"edit", "write"})
        assert "prepare_changeset" not in names
        assert len(names) == len(set(names))


@pytest.mark.parametrize("backend", ("disabled", "local_subprocess"))
def test_shell_is_not_offered_when_the_executor_backend_cannot_run_it(
    backend: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_executor_backend(monkeypatch, backend)

    for model_id in SUPPORTED_MODEL_IDS:
        names = _tool_names(model_id)

        assert "shell" not in names
        assert names[:4] == ("read", "glob", "grep", "question")
        mutation_names = set(names) & {"patch", "edit", "write"}
        assert mutation_names in ({"patch"}, {"edit", "write"})


@pytest.mark.parametrize("backend", ("docker", "disabled", "local_subprocess"))
def test_todo_is_not_offered_in_any_workspace_tool_profile(backend, monkeypatch) -> None:
    _set_executor_backend(monkeypatch, backend)
    for model_id in (*SUPPORTED_MODEL_IDS, "smoke-assistant-v1"):
        assert "todo" not in _tool_names(model_id)


def test_todo_cannot_be_resolved_by_name() -> None:
    with pytest.raises(CandidateWorkspaceToolRegistryError, match="candidate_workspace_tool_unknown:todo"):
        tool_definitions_for_names(("todo",))


def test_all_workspace_tool_schemas_use_plain_object_roots() -> None:
    forbidden_root_keywords = {
        "allOf",
        "anyOf",
        "const",
        "enum",
        "not",
        "oneOf",
    }

    for model_id in SUPPORTED_MODEL_IDS:
        for definition in tool_definitions_for_provider(_Provider(model=model_id)):
            assert definition.parameters["type"] == "object"
            assert forbidden_root_keywords.isdisjoint(definition.parameters)
