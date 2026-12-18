"""The Assistant `write` tool definition, one for every task family (L201)."""

from app.providers.contracts import AssistantToolDefinition

WRITE_TOOL_DEFINITION = AssistantToolDefinition(
    name="write",
        description=(
        "Write the complete text of one or more of the user's documents in one call: complete HTML for a file whose path ends in .html or that has a content_mode, Markdown for any other file. Use it for a whole draft, a whole-document replacement, or a new file in Outputs. To change part of a file, use edit, also for changes in several places. A successful write goes into the documents at once. Creating a file does not link it to a deliverable slot."
    ),
    parameters={
        "type": "object",
        "additionalProperties": False,
        "required": ["summary", "rationale", "files"],
        "properties": {
            "summary": {
                "type": "string",
                "minLength": 1,
                "maxLength": 500,
                "description": "What the change does, in a few words. Top level only, never inside files[].",
            },
            "rationale": {
                "type": "string",
                "minLength": 1,
                "maxLength": 2_000,
                "description": "Why the request needs this change. Top level only, never inside files[].",
            },
            "note": {
                "type": "string",
                "maxLength": 2_000,
                "description": "One sentence the user sees: which files changed and what changed.",
            },
            "files": {
                "type": "array",
                "minItems": 1,
                "maxItems": 16,
                "description": "Every file this write changes or creates. summary, rationale and supersede_pending stay at the top level.",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["path"],
                    "properties": {
                        "path": {"description": 'The workspace path of the file.', "type": "string", "minLength": 1, "maxLength": 256},
                        "content": {"description": 'The complete text of the file: complete HTML for a file whose path ends in .html or that has a content_mode, Markdown for any other file.', "type": "string", "maxLength": 200_000},
                        "staged_output_id": {"description": 'The id of a file made by a staging tool. Not together with content.', "type": "string", "minLength": 1},
                        "base_revision_id": {"description": 'Required for an existing file. Use the revision ID from your latest read. Omit for a new file.', "type": "string", "minLength": 1},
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
                    },
                    "oneOf": [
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
                    ],
                },
            },
            "supersede_pending": {
                "type": "boolean",
                "default": True,
                "description": "Always true. Top level only, never inside files[].",
            },
        },
    },
)
