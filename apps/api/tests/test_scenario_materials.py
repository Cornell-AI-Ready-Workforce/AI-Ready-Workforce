from pathlib import Path

import pytest

from app.core.output_html import canonicalize_output
from app.services.scenario_materials import authored_material_content

TEMPLATE = Path(__file__).resolve().parents[1] / "app/resources/output_templates/document.html"
OUTPUT = {"content_mode": "output_html_v1", "artifact_type": "html"}


def test_output_material_is_stored_canonical():
    authored = TEMPLATE.read_text()
    assert authored_material_content(authored, OUTPUT, "materials/attempt_1/memo") == canonicalize_output(authored).decode("utf-8")


def test_invalid_output_material_names_the_rule_and_the_material():
    with pytest.raises(ValueError, match=r"^output_html_invalid:[a-z_]+: materials/attempt_1/memo$"):
        authored_material_content("<script>alert(1)</script>", OUTPUT, "materials/attempt_1/memo")


def test_other_materials_stay_as_authored():
    assert authored_material_content("# Notes", {"artifact_type": "markdown"}, "notes") == "# Notes"
