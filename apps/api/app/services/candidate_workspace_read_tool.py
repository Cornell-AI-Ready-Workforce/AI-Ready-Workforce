"""The Assistant `read` tool definition and its source rule. A long file is read in parts (H14)."""

from typing import Any

from app.providers.contracts import AssistantToolDefinition


def reads_as_projection(result: dict[str, Any]) -> bool:
    """A source reads as its text projection at any size (source-html-v1.md § Text projection);
    other formats return the stored content until it passes the per-call budget."""
    return (result.get("metadata") or {}).get("content_mode") == "source_html_v1"

READ_TOOL_DEFINITION = AssistantToolDefinition(
    name="read",
    description=(
        "Read one visible workspace file by artifact_id or by path. Give exactly one of the two. "
        "A long file is returned in parts. The notice at the end of a part gives the byte position "
        "where it stopped. To read the next part, send that number as offset."
    ),
    parameters={
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "artifact_id": {"description": 'The id of one visible file. Give this or path, not both.', "type": "string", "minLength": 1},
            "path": {"description": 'The workspace path of the file. For read, give this or artifact_id, not both.', "type": "string", "minLength": 1},
            "offset": {"description": "The byte position to start at, from a part's notice. The default is 0.",
                       "type": "integer", "minimum": 0},
            "length": {"description": "The most bytes to return. Leave it out to get as much as one result holds.",
                       "type": "integer", "minimum": 1},
        },
    },
)
