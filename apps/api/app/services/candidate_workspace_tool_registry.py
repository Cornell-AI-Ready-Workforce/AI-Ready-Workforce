from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from typing import Protocol

from app.core.config import get_settings
from app.providers.contracts import AssistantToolDefinition
from app.providers.model_catalog import MODEL_CAPABILITIES
from app.services.candidate_workspace_read_tool import GROUPED_READ_TOOL_DEFINITION, READ_TOOL_DEFINITION
from app.services.candidate_workspace_write_tool import WRITE_TOOL_DEFINITION as _WRITE_TOOL_DEFINITION


class CandidateWorkspaceToolRegistryError(ValueError):
    pass


class UnsupportedCandidateWorkspaceToolModelError(
    CandidateWorkspaceToolRegistryError
):
    def __init__(self, model_id: str) -> None:
        self.model_id = model_id
        super().__init__(f"candidate_workspace_tool_model_unsupported:{model_id}")


READ_ONLY_WORKSPACE_TOOL_NAMES = frozenset({"read", "glob", "grep"})
CONTINUATION_WORKSPACE_TOOL_NAMES = READ_ONLY_WORKSPACE_TOOL_NAMES | {"shell"}
MUTATION_WORKSPACE_TOOL_NAMES = frozenset({"patch", "edit", "write"})
PERSISTED_WORKSPACE_TOOL_NAMES = (
    CONTINUATION_WORKSPACE_TOOL_NAMES
    | MUTATION_WORKSPACE_TOOL_NAMES
    | {"question", "todo"}  # Stored rows from before L700 need the todo name.
)


_BASE_WORKSPACE_TOOL_DEFINITIONS = (
    READ_TOOL_DEFINITION,
    AssistantToolDefinition(
        name="glob",
        description=(
            "List the visible workspace files whose paths match a pattern."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["pattern"],
            "properties": {
                "pattern": {"description": 'The pattern matched against visible file paths.', "type": "string", "minLength": 1, "maxLength": 256},
            },
        },
    ),
    AssistantToolDefinition(
        name="grep",
        description=(
            "Find literal text in the visible workspace files. The query is not a regular expression."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["query"],
            "properties": {
                "query": {"description": 'The literal text to search for.', "type": "string", "minLength": 1, "maxLength": 512},
                "path_pattern": {"description": 'Limits the search to files whose path matches this pattern.', "type": "string", "minLength": 1, "maxLength": 256},
                "case_sensitive": {"description": 'Whether letter case must match.', "type": "boolean", "default": False},
                "max_results": {"description": 'The most matches to return.', "type": "integer", "minimum": 1, "maximum": 100, "default": 50},
            },
        },
    ),
    AssistantToolDefinition(
        name="question",
        description=(
            "Ask the user one question when they have to decide something before you can continue. Give two or three options and say whether a free-text answer is allowed. Never fill in a default answer. The turn ends with the question."
        ),
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["prompt", "options", "allow_free_text"],
            "properties": {
                "prompt": {"description": 'The decision the user has to make, in one sentence.', "type": "string", "minLength": 1},
                "options": {"description": 'Two or three choices. No default.',
                    "type": "array",
                    "minItems": 2,
                    "maxItems": 3,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["id", "label"],
                        "properties": {
                            "id": {"description": 'A short id for this item.', "type": "string", "minLength": 1},
                            "label": {"description": 'What this item is, in a few words.', "type": "string", "minLength": 1},
                            "description": {"description": 'What this choice does.', "type": "string", "minLength": 1},
                        },
                    },
                },
                "allow_free_text": {"description": 'Whether the user may answer with something not listed.', "type": "boolean"},
            },
        },
    ),
)


_SHELL_TOOL_DEFINITION = AssistantToolDefinition(
    name="shell",
        description=(
        "Run a command in the isolated workspace sandbox to compute or build files. It has no network and no host files. A file it makes reaches a document only through a successful change call."
    ),
    parameters={
        "type": "object",
        "additionalProperties": False,
        "required": ["command"],
        "properties": {
            "command": {"description": 'The command to run in the sandbox.',
                "type": "string",
                "minLength": 1,
                "maxLength": 16_384,
            },
        },
    },
)

_PATCH_TOOL_DEFINITION = AssistantToolDefinition(
    name="patch",
        description=(
        "Change one or more of the user's documents in one call: exact-text replacements per file. Put the whole coherent change in this call. A successful change goes into the documents at once."
    ),
    parameters={
        "type": "object",
        "additionalProperties": False,
        "required": ["summary", "rationale", "files"],
        "properties": {
            "summary": {"description": 'What the change does, in a few words.', "type": "string", "minLength": 1, "maxLength": 500},
            "rationale": {"description": 'Why the request needs this change.', "type": "string", "minLength": 1, "maxLength": 2_000},
            "files": {"description": 'Every file this call changes or creates.',
                "type": "array",
                "minItems": 1,
                "maxItems": 16,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["path"],
                    "properties": {
                        "path": {"description": 'The workspace path of the file.', "type": "string", "minLength": 1, "maxLength": 256},
                        "base_revision_id": {"description": 'The current revision of an existing file, from your latest read. Never for a new path.', "type": "string", "minLength": 1},
                        "staged_output_id": {"description": 'The id of a file made by a staging tool. Not together with content.', "type": "string", "minLength": 1},
                        "artifact_type": {"description": 'The kind of a new file.',
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 64,
                        },
                        "title": {"description": 'The displayed name of a new file.',
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 255,
                        },
                        "hunks": {"description": 'The exact-text replacements in this file.',
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 50,
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["old_text", "new_text"],
                                "properties": {
                                    "old_text": {"description": 'The exact existing text to replace.',
                                        "type": "string",
                                        "minLength": 1,
                                        "maxLength": 100_000,
                                    },
                                    "new_text": {"description": 'The text that replaces it.',
                                        "type": "string",
                                        "maxLength": 100_000,
                                    },
                                },
                            },
                        },
                    },
                    "oneOf": [
                        {
                            "required": ["base_revision_id", "hunks"],
                            "not": {
                                "anyOf": [
                                    {"required": ["staged_output_id"]},
                                    {"required": ["artifact_type"]},
                                    {"required": ["title"]},
                                ]
                            },
                        },
                        {
                            "required": ["staged_output_id"],
                            "not": {
                                "anyOf": [
                                    {"required": ["base_revision_id"]},
                                    {"required": ["hunks"]},
                                ]
                            },
                        },
                    ],
                },
            },
            "supersede_pending": {"description": 'Always true.', "type": "boolean", "default": True},
        },
    },
)

_EDIT_TOOL_DEFINITION = AssistantToolDefinition(
    name="edit",
        description=(
        "Change part of one or more of the user's documents in one call, by exact-text replacement. Put the whole coherent change in this call. A successful change goes into the documents at once."
    ),
    parameters={
        "type": "object",
        "additionalProperties": False,
        "required": ["summary", "rationale", "changes"],
        "properties": {
            "summary": {
                "type": "string",
                "minLength": 1,
                "maxLength": 500,
                "description": "What the change does, in a few words. Top level only, never inside changes[].",
            },
            "rationale": {
                "type": "string",
                "minLength": 1,
                "maxLength": 2_000,
                "description": "Why the request needs this change. Top level only, never inside changes[].",
            },
            "changes": {"description": 'Every file this edit changes; one entry per file.',
                "type": "array",
                "minItems": 1,
                "maxItems": 100,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["path", "base_revision_id", "old_text", "new_text"],
                    "properties": {
                        "path": {"description": 'The workspace path of the file.', "type": "string", "minLength": 1, "maxLength": 256},
                        "base_revision_id": {"description": 'The current revision of an existing file, from your latest read. Never for a new path.', "type": "string", "minLength": 1},
                        "old_text": {"description": 'The exact existing text to replace.',
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 100_000,
                        },
                        "new_text": {"description": 'The text that replaces it.', "type": "string", "maxLength": 100_000},
                        "replace_all": {"description": 'Whether to replace every match of old_text.', "type": "boolean", "default": False},
                    },
                },
            },
            "supersede_pending": {
                "type": "boolean",
                "default": True,
                "description": "Always true. Top level only, never inside changes[].",
            },
        },
    },
)


def _with_note(tool: AssistantToolDefinition) -> AssistantToolDefinition:
    parameters = deepcopy(tool.parameters)
    note = _WRITE_TOOL_DEFINITION.parameters["properties"]["note"]
    parameters["properties"]["note"] = {**note, "minLength": 1}
    parameters["required"].append("note")
    return replace(tool, parameters=parameters)


def _inline_mutation(tool: AssistantToolDefinition) -> AssistantToolDefinition:
    """The model stages files through shell. The compiler already defaults supersede_pending to true."""
    parameters = deepcopy(tool.parameters)
    fields = parameters["properties"]
    del fields["supersede_pending"]
    if "files" in fields:
        files = fields["files"]
        item = files["items"]
        del item["oneOf"], item["properties"]["staged_output_id"]
        if tool.name == "write":
            files["description"] = "Every file this write changes or creates."
            item["required"].append("content")
        else:
            files["description"] = "Every file this call changes."
            item["required"].extend(["base_revision_id", "hunks"])
            del item["properties"]["artifact_type"], item["properties"]["title"]
    return replace(tool, parameters=parameters)


_GENERIC_WITH_SHELL = {
    "read": GROUPED_READ_TOOL_DEFINITION,
    "edit": _with_note(_EDIT_TOOL_DEFINITION),
    "write": _with_note(_WRITE_TOOL_DEFINITION),
    "patch": _with_note(_PATCH_TOOL_DEFINITION),
}

_GENERIC_WITHOUT_SHELL = {
    "read": GROUPED_READ_TOOL_DEFINITION,
    "edit": _inline_mutation(_GENERIC_WITH_SHELL["edit"]),
    "write": _inline_mutation(_GENERIC_WITH_SHELL["write"]),
    "patch": _inline_mutation(_GENERIC_WITH_SHELL["patch"]),
}

_DEFINITIONS_BY_NAME = {
    definition.name: definition
    for definition in (
        *_BASE_WORKSPACE_TOOL_DEFINITIONS,
        _SHELL_TOOL_DEFINITION,
        _PATCH_TOOL_DEFINITION,
        _EDIT_TOOL_DEFINITION,
        _WRITE_TOOL_DEFINITION,
    )
}

COMMON_WORKSPACE_TOOL_NAMES = ("read", "glob", "grep", "question", "shell")
WORKSPACE_TOOL_DEFINITIONS = tuple(
    _DEFINITIONS_BY_NAME[name] for name in COMMON_WORKSPACE_TOOL_NAMES
)


def tool_definitions_for_names(
    names: tuple[str, ...],
) -> tuple[AssistantToolDefinition, ...]:
    """Resolve an explicit ordered tool manifest without consulting runtime settings."""

    unknown = [name for name in names if name not in _DEFINITIONS_BY_NAME]
    if unknown:
        raise CandidateWorkspaceToolRegistryError(
            f"candidate_workspace_tool_unknown:{','.join(unknown)}"
        )
    return tuple(_DEFINITIONS_BY_NAME[name] for name in names)

class CandidateWorkspaceToolProvider(Protocol):
    model: str


def _offered_workspace_tool_definitions() -> tuple[AssistantToolDefinition, ...]:
    # Only the docker executor can run shell; offering the tool on any other
    # backend makes every shell invocation a terminal turn failure.
    if get_settings().session_executor_backend.strip().lower() == "docker":
        return WORKSPACE_TOOL_DEFINITIONS
    return tuple(
        definition
        for definition in WORKSPACE_TOOL_DEFINITIONS
        if definition.name != "shell"
    )


def tool_definitions_for_model(model_id: str) -> tuple[AssistantToolDefinition, ...]:
    capability = MODEL_CAPABILITIES.get(model_id)
    mutation_style = capability.mutation_style if capability else None
    workspace_definitions = _offered_workspace_tool_definitions()
    if model_id == "smoke-assistant-v1":
        # The smoke model edits with patch and creates files with write, so a smoke stack reaches H30 creation.
        return (*workspace_definitions, _PATCH_TOOL_DEFINITION, _WRITE_TOOL_DEFINITION)
    if mutation_style == "patch":
        return (*workspace_definitions, _PATCH_TOOL_DEFINITION)
    if mutation_style == "edit_write":
        return (
            *workspace_definitions,
            _EDIT_TOOL_DEFINITION,
            _WRITE_TOOL_DEFINITION,
        )
    raise UnsupportedCandidateWorkspaceToolModelError(model_id)


def tool_definitions_for_provider(
    provider: CandidateWorkspaceToolProvider,
    *,
    assistant_persona: str | None = None,
) -> tuple[AssistantToolDefinition, ...]:
    definitions = tool_definitions_for_model(provider.model)
    if assistant_persona != "generic_v3":
        return definitions
    variants = _GENERIC_WITH_SHELL if _SHELL_TOOL_DEFINITION in definitions else _GENERIC_WITHOUT_SHELL
    return tuple(variants.get(tool.name, tool) for tool in definitions)
