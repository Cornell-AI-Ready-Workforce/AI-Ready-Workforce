"""Candidate save bodies for the explicit artifact formats exercised by the bench."""
from html import escape
from uuid import uuid4

TEXT_FORMATS = {"text", "csv", "json", "html_text"}


class UnsupportedArtifactFormat(ValueError):
    """A code-defined format ID, with no artifact body or path in the diagnostic."""

    def __init__(self, format_id):
        super().__init__(f"scale_artifact_format_unsupported:{format_id}")


def revision_payload(artifact, *, content=None):
    """Use the server's resolved format and the same save shape as its candidate editor."""
    format_id = artifact["format"]
    client_save_id = str(uuid4())
    if format_id == "output_html_v1":
        from scripts.seed_qa_output import build_output_revision_payload
        payload = build_output_revision_payload(artifact, client_save_id=client_save_id)
        operation = payload["ops"][0]
        text = content if content is not None else operation["html"] + " " + client_save_id[:8]
        operation["html"] = escape(text)
        return payload
    if format_id in TEXT_FORMATS:
        revision = artifact["latest_revision"]
        return {"base_revision_id": revision["revision_id"], "base_content_hash": revision["content_hash"],
                "client_save_id": client_save_id,
                "content": content if content is not None else revision["content"] + "\n"}
    raise UnsupportedArtifactFormat(format_id)


def batch_revision_payload(artifact, contents, cycle):
    """Structured saves mutate the current body; text saves alternate the two authored revisions."""
    content = None
    if artifact["format"] in TEXT_FORMATS and contents is not None:
        content = contents[cycle % 2]
        if content == artifact["latest_revision"]["content"]:
            content = contents[(cycle + 1) % 2]
    return revision_payload(artifact, content=content)


async def save_artifact(request, root, headers, participant, cycle):
    path = root + f"/workspace/artifacts/{participant['artifact_id']}"
    artifact = await request("GET", path, "artifact_read", headers)
    if artifact is None:
        return False
    payload = batch_revision_payload(artifact, participant.get("save_contents"), cycle)
    return await request("POST", path + "/revisions", "artifact_save", headers,
                         expected=201, json=payload) is not None
