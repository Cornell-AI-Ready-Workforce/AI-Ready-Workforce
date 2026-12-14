from app.services.candidate_workspace import artifact_path
from app.content.candidate_workspace_identity import workspace_content_hash


def test_workspace_artifact_identity_uses_one_path_and_hash_contract():
    content = {"b": 2, "a": 1}

    assert workspace_content_hash(content) == workspace_content_hash({"a": 1, "b": 2})
    assert artifact_path(
        {
            "title": "fallback\\memo.md",
            "latest_revision": {"metadata": {}},
        }
    ) == "fallback/memo.md"
    assert artifact_path(
        {
            "title": "ignored.md",
            "latest_revision": {"metadata": {"path": "outputs\\memo.md"}},
        }
    ) == "outputs/memo.md"


def test_known_file_extensions_match_frontend_contract():
    from app.content.file_extensions import KNOWN_FILE_EXTENSIONS

    # The frontend test pins the same list on purpose.
    assert KNOWN_FILE_EXTENSIONS == {
        "md", "markdown", "txt", "csv", "tsv", "json", "html", "htm",
        "xml", "yaml", "yml", "xlsx", "xls", "pdf", "docx", "doc",
        "pptx", "ppt", "png", "jpg", "jpeg", "gif", "svg",
    }
