from app.services.observable_evidence import surface_text


def test_surface_text_extracts_json_and_document_blocks():
    assert surface_text('{"type": "text", "text": "First line"}') == "First line"
    assert surface_text('["First line", "Second line"]') == "First line\nSecond line"
    assert surface_text({
        "schema_version": "document_v1",
        "blocks": [{"text": "First line"}, {"text": "Second line"}],
    }) == "First line\nSecond line"
