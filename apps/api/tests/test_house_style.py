from copy import deepcopy
from typing import Any

from pydantic import ValidationError
import pytest

from app.content.cowork_look import legacy_accent_look
from app.schemas.document_look import DocumentLook, LookValidationError
from app.services.cowork_look import snapshot_brief_look


HOUSE_LOOK: dict[str, Any] = {
    "light": {"doc-accent": "#c50f2d", "doc-accent-fill": "#c8102e", "doc-on-accent": "#ffffff"},
    "dark": {"doc-accent": "#f4878f", "doc-accent-fill": "#6b1d25", "doc-on-accent": "#f8e7e8"},
    "font_family": "Arial, Helvetica, sans-serif",
    "house_style": {"cell_highlights": [
        {"match": "equals", "text": "PTO", "fill": {"light": "#f8cbad", "dark": "#5e3a22"}},
        {"match": "starts_with", "text": "TRAVEL", "fill": {"light": "#ffe699", "dark": "#554612"}},
        {"match": "starts_with", "text": "NEW HIRE START", "accent_text": True},
    ]},
}
FILL_RULE = HOUSE_LOOK["house_style"]["cell_highlights"][0]


def test_house_style_accepts_the_frozen_example_and_normalizes_without_mutation():
    look = deepcopy(HOUSE_LOOK)
    look["house_style"]["cell_highlights"][0]["fill"]["light"] = "#F8CBAD"
    original = deepcopy(look)
    assert DocumentLook.model_validate(look).model_dump(mode="json") == HOUSE_LOOK
    assert look == original


@pytest.mark.parametrize("style", [{}, {"cell_highlights": []}])
def test_empty_house_style_stays_enabled(style):
    look = DocumentLook.model_validate({**HOUSE_LOOK, "house_style": style})
    assert look.model_dump(mode="json")["house_style"] == {"cell_highlights": []}


@pytest.mark.parametrize("length", [1, 80])
def test_house_style_accepts_text_boundaries_and_twelve_distinct_rules(length):
    rules = [{"match": "equals", "text": str(index) * length, "accent_text": True} for index in range(10)]
    rules.extend([
        {"match": "equals", "text": "PTO", "accent_text": True},
        {"match": "starts_with", "text": "PTO", "accent_text": True},
    ])
    look = DocumentLook.model_validate({**HOUSE_LOOK, "house_style": {"cell_highlights": rules}})
    assert look.model_dump(mode="json")["house_style"]["cell_highlights"] == rules


@pytest.mark.parametrize(("style", "path"), [
    (None, ""), ([], ""), (True, ""),
    ({"other": []}, ":other"),
    ({"cell_highlights": None}, ":cell_highlights"),
    ({"cell_highlights": {}}, ":cell_highlights"),
    ({"cell_highlights": (FILL_RULE,)}, ":cell_highlights"),
    ({"cell_highlights": [FILL_RULE] * 13}, ":cell_highlights"),
    ({"cell_highlights": [FILL_RULE, deepcopy(FILL_RULE)]}, ":cell_highlights:1"),
    ({"cell_highlights": [None]}, ":cell_highlights:0"),
])
def test_house_style_refuses_invalid_objects_lists_and_duplicates(style, path):
    _assert_refusal({**HOUSE_LOOK, "house_style": style}, "look_value:house_style" + path)


@pytest.mark.parametrize(("updates", "remove", "field"), [
    ({"extra": True}, None, ":extra"),
    ({"match": "contains"}, None, ":match"),
    ({"match": 1}, None, ":match"),
    ({}, "match", ":match"),
    ({}, "text", ":text"),
    ({"text": ""}, None, ":text"),
    ({"text": " PTO"}, None, ":text"),
    ({"text": "PTO "}, None, ":text"),
    ({"text": "X" * 81}, None, ":text"),
    ({"text": 123}, None, ":text"),
    ({"accent_text": True}, None, ""),
    ({}, "fill", ""),
    ({"accent_text": False}, "fill", ":accent_text"),
    ({"accent_text": 1}, "fill", ":accent_text"),
    ({"accent_text": None}, "fill", ":accent_text"),
    ({"fill": None}, None, ":fill"),
    ({"fill": []}, None, ":fill"),
    ({"fill": {"light": "#f8cbad"}}, None, ":fill:dark"),
    ({"fill": {"dark": "#5e3a22"}}, None, ":fill:light"),
    ({"fill": {"light": "#f8cbad", "dark": "#5e3a22", "other": "#ffffff"}}, None, ":fill:other"),
])
def test_house_style_rule_failures_name_the_exact_key_path(updates, remove, field):
    rule = {**deepcopy(FILL_RULE), **updates}
    if remove:
        rule.pop(remove)
    _assert_refusal({**HOUSE_LOOK, "house_style": {"cell_highlights": [rule]}},
                    "look_value:house_style:cell_highlights:0" + field)


@pytest.mark.parametrize("control", ["\x00", "\t", "\n", "\x1f", "\x7f", "\x85", "\x9f"])
def test_house_style_text_refuses_c0_and_c1_control_characters(control):
    rule = {**FILL_RULE, "text": "P" + control + "TO"}
    _assert_refusal({**HOUSE_LOOK, "house_style": {"cell_highlights": [rule]}},
                    "look_value:house_style:cell_highlights:0:text")


@pytest.mark.parametrize("theme,colour", [
    pytest.param("light", "#abc", id="#abc-light"),
    pytest.param("light", "#gg0000", id="#gg0000-light"),
    pytest.param("light", "red", id="red-light"),
    pytest.param("light", "#12345678", id="#12345678-light"),
    pytest.param("light", "#123456\n", id="#123456\n-light"),
    pytest.param("light", 123456, id="123456-light"),
    pytest.param("dark", "#abc", id="#abc-dark"),
])
def test_house_style_fill_refuses_bad_hex_with_the_theme_path(theme, colour):
    rule = deepcopy(FILL_RULE)
    rule["fill"][theme] = colour
    _assert_refusal({**HOUSE_LOOK, "house_style": {"cell_highlights": [rule]}},
                    "look_value:house_style:cell_highlights:0:fill:" + theme)


@pytest.mark.parametrize(("theme", "colour"), [("light", "#1f2633"), ("dark", "#ebe9e4")])
def test_house_style_fill_contrast_uses_the_base_foreground_in_each_theme(theme, colour):
    look = deepcopy(HOUSE_LOOK)
    look["house_style"]["cell_highlights"][1]["fill"][theme] = colour
    _assert_refusal(look, f"look_contrast:{theme}:--doc-fg:cell_highlights[1]:1.00")


@pytest.mark.parametrize(("theme", "colour", "ratio"), [
    ("light", "#8b8b8b", "4.46"), ("dark", "#6a6a6a", "4.46"),
])
def test_house_style_refuses_fill_just_below_the_readability_floor(theme, colour, ratio):
    look = deepcopy(HOUSE_LOOK)
    look["house_style"]["cell_highlights"][0]["fill"][theme] = colour
    _assert_refusal(look, f"look_contrast:{theme}:--doc-fg:cell_highlights[0]:{ratio}")


@pytest.mark.parametrize(("theme", "colour"), [("light", "#8c8c8c"), ("dark", "#696969")])
def test_house_style_accepts_fill_just_above_the_readability_floor(theme, colour):
    look = deepcopy(HOUSE_LOOK)
    look["house_style"]["cell_highlights"][0]["fill"][theme] = colour
    assert DocumentLook.model_validate(look).model_dump(mode="json") == look


def _assert_refusal(look: Any, reason: str) -> None:
    with pytest.raises(ValidationError) as refused:
        DocumentLook.model_validate(look)
    error = refused.value.errors()[0]
    assert error["msg"] == "Value error, " + reason
    assert isinstance(error["ctx"]["error"], LookValidationError)


def test_look_without_house_style_keeps_its_stored_dump_bytes_and_frozen_alias(monkeypatch):
    monkeypatch.setenv("AIW_LEGACY_DOCUMENT_ACCENT", "legacy_red")
    look = {key: value for key, value in HOUSE_LOOK.items() if key != "house_style"}
    expected = ('{"light":{"doc-accent":"#c50f2d","doc-accent-fill":"#c8102e","doc-on-accent":"#ffffff"},'
                '"dark":{"doc-accent":"#f4878f","doc-accent-fill":"#6b1d25","doc-on-accent":"#f8e7e8"},'
                '"font_family":"Arial, Helvetica, sans-serif"}')
    assert DocumentLook.model_validate(look).model_dump_json() == expected
    alias = legacy_accent_look("legacy_red")
    assert alias == {key: HOUSE_LOOK[key] for key in ("light", "dark")}
    assert "house_style" not in DocumentLook.model_validate(alias).model_dump()


def test_snapshot_brief_reader_preserves_house_style_without_changing_the_snapshot():
    snapshot = {"flow_config": {"look": deepcopy(HOUSE_LOOK)}}
    original = deepcopy(snapshot)
    assert snapshot_brief_look(snapshot) == {"look": HOUSE_LOOK}
    assert snapshot == original
