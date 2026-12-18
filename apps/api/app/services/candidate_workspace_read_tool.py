"""The Assistant `read` tool definition and its source rule. A long file is read in parts (H14)."""

from typing import Any

from app.providers.contracts import AssistantToolDefinition


def reads_as_projection(result: dict[str, Any]) -> bool:
    """A source reads as its text projection at any size (source-html-v1.md § Text projection);
    other formats return the stored content until it passes the per-call budget."""
    return (result.get("metadata") or {}).get("content_mode") == "source_html_v1"

MAX_READ_PATHS = 4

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

_READ_FIELDS = READ_TOOL_DEFINITION.parameters["properties"]
GROUPED_READ_TOOL_DEFINITION = AssistantToolDefinition(
    name="read",
    description=(
        "Read one file by artifact_id or path. Optionally pass offset and length in bytes to read a range. If"
        " the result is truncated, the notice gives the next byte offset; call again for the same file with "
        "that offset to continue. When you need 2 to 4 distinct visible workspace files independently, pass "
        "them together as paths in one call instead of making separate calls. Use exactly one of artifact_id,"
        " path, or paths per call. Use offset and length only with a single-file read. A paths call returns "
        "files in request order, one per path, each with its content and revision or an error. To continue a "
        "file truncated in a paths call, read that file alone by path with the notice's offset."
    ),
    parameters={
        **READ_TOOL_DEFINITION.parameters,
        "properties": {
            **_READ_FIELDS,
            "artifact_id": {**_READ_FIELDS["artifact_id"], "description": "ID of one artifact to read. Use instead of path or paths."},
            "path": {**_READ_FIELDS["path"], "description": "Visible workspace path of one file to read. Use instead of artifact_id or paths."},
            "paths": {
                "description": (
                    "List of 2 to 4 distinct visible workspace paths to read in one call. Use instead of artifact_id or "
                    "path. Do not combine with offset or length."
                ),
                "type": "array",
                "minItems": 2,
                "maxItems": MAX_READ_PATHS,
                "items": {"type": "string", "minLength": 1, "maxLength": 256},
            },
        },
    },
)
