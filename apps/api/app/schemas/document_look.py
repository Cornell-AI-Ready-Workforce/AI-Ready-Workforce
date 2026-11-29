"""Closed look values with the output validator's contrast contract."""

from collections.abc import Mapping
import re
from typing import Annotated, Any, Literal
from unicodedata import category

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from app.content.font_families import valid_font_family
from app.content.output_html_rules import COLOR_TOKENS, MIN_CONTRAST, THEMES
from app.core.css_lexer import CSSLexError, tokenize
from app.core.output_html_declarations import LOW_CONTRAST, _contrast

_HEX = re.compile(r"#[0-9a-fA-F]{6}\Z")
_TOKENS = ("doc-accent", "doc-accent-fill", "doc-on-accent")
_FLOOR = (("--doc-accent", "--doc-bg"), ("--doc-accent", "--doc-surface"),
          ("--doc-on-accent", "--doc-accent-fill"))
HexColour = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


class LookValidationError(ValueError):
    """A look authoring refusal safe to return without the request body."""


class LookPalette(BaseModel):
    model_config = ConfigDict(extra="forbid", serialize_by_alias=True)

    doc_accent: HexColour = Field(alias="doc-accent")
    doc_accent_fill: HexColour = Field(alias="doc-accent-fill")
    doc_on_accent: HexColour = Field(alias="doc-on-accent")


class CellHighlightFill(BaseModel):
    model_config = ConfigDict(extra="forbid")

    light: HexColour
    dark: HexColour


class CellHighlight(BaseModel):
    model_config = ConfigDict(extra="forbid")

    match: Literal["equals", "starts_with"]
    text: str = Field(min_length=1, max_length=80)
    fill: CellHighlightFill | SkipJsonSchema[None] = Field(default=None, exclude_if=lambda value: value is None)
    accent_text: Literal[True] | SkipJsonSchema[None] = Field(default=None, exclude_if=lambda value: value is None)


class HouseStyle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cell_highlights: list[CellHighlight] = Field(default_factory=list, max_length=12)


def _house_style(value: Any) -> dict[str, Any]:
    path = "look_value:house_style"
    if not isinstance(value, Mapping):
        raise LookValidationError(path)
    unknown = value.keys() - {"cell_highlights"}
    if unknown:
        raise LookValidationError(f"{path}:{min(unknown)}")
    path += ":cell_highlights"
    rules = value.get("cell_highlights", [])
    if not isinstance(rules, list) or len(rules) > 12:
        raise LookValidationError(path)
    normalized = []
    seen = set()
    for index, rule in enumerate(rules):
        rule_path = f"{path}:{index}"
        if not isinstance(rule, Mapping):
            raise LookValidationError(rule_path)
        unknown = rule.keys() - {"match", "text", "fill", "accent_text"}
        if unknown:
            raise LookValidationError(f"{rule_path}:{min(unknown)}")
        if rule.get("match") not in ("equals", "starts_with"):
            raise LookValidationError(f"{rule_path}:match")
        text = rule.get("text")
        if (not isinstance(text, str) or not 1 <= len(text) <= 80 or text != text.strip()
                or any(category(character) == "Cc" for character in text)):
            raise LookValidationError(f"{rule_path}:text")
        key = (rule["match"], text)
        if key in seen:
            raise LookValidationError(rule_path)
        seen.add(key)
        if ("fill" in rule) == ("accent_text" in rule):
            raise LookValidationError(rule_path)
        result = dict(rule)
        if "accent_text" in rule:
            if rule["accent_text"] is not True:
                raise LookValidationError(f"{rule_path}:accent_text")
        else:
            fill = rule["fill"]
            if not isinstance(fill, Mapping):
                raise LookValidationError(f"{rule_path}:fill")
            unknown = fill.keys() - {"light", "dark"}
            if unknown:
                raise LookValidationError(f"{rule_path}:fill:{min(unknown)}")
            colors = {}
            for theme in ("light", "dark"):
                color = fill.get(theme)
                if not isinstance(color, str) or _HEX.fullmatch(color) is None:
                    raise LookValidationError(f"{rule_path}:fill:{theme}")
                colors[theme] = color.lower()
            result["fill"] = colors
        normalized.append(result)
    return {"cell_highlights": normalized}


class DocumentLook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    light: LookPalette
    dark: LookPalette
    font_family: str | None = Field(default=None, max_length=200, exclude_if=lambda value: value is None)
    house_style: HouseStyle | SkipJsonSchema[None] = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="before")
    @classmethod
    def validate_values(cls, value: Any) -> Any:
        if not isinstance(value, Mapping):
            raise LookValidationError("look_value:look")
        unknown = value.keys() - {"light", "dark", "font_family", "house_style"}
        if unknown:
            raise LookValidationError(f"look_value:{min(unknown)}")
        result = dict(value)
        if "house_style" in value:
            result["house_style"] = _house_style(value["house_style"])
        for theme in ("light", "dark"):
            palette = value.get(theme)
            if not isinstance(palette, Mapping):
                raise LookValidationError(f"look_value:{theme}")
            unknown = palette.keys() - set(_TOKENS)
            if unknown:
                raise LookValidationError(f"look_value:{theme}:{min(unknown)}")
            normalized = {}
            for token in _TOKENS:
                color = palette.get(token)
                if not isinstance(color, str) or _HEX.fullmatch(color) is None:
                    raise LookValidationError(f"look_value:{theme}:{token}")
                normalized[token] = color.lower()
            result[theme] = normalized
        font = value.get("font_family")
        if font is not None:
            if not valid_font_family(font):
                raise LookValidationError("look_value:font_family")
            try:
                tokenize(font)
            except CSSLexError:
                raise LookValidationError("look_value:font_family") from None
        return result

    @model_validator(mode="after")
    def validate_contrast(self) -> DocumentLook:
        for theme in ("light", "dark"):
            palette = {**THEMES[theme], **{f"--{key}": value for key, value in
                       getattr(self, theme).model_dump().items()}}
            for text, background in _FLOOR:
                ratio = _contrast(palette[text], palette[background])
                if ratio < MIN_CONTRAST:
                    raise LookValidationError(f"look_contrast:{theme}:{text}:{background}:{ratio:.2f}")
            for text in sorted(COLOR_TOKENS):
                for background in sorted(COLOR_TOKENS):
                    ratio = _contrast(palette[text], palette[background])
                    if ratio < MIN_CONTRAST and (text, background) not in LOW_CONTRAST:
                        raise LookValidationError(f"look_contrast:{theme}:{text}:{background}:{ratio:.2f}")
            if self.house_style is not None:
                for index, rule in enumerate(self.house_style.cell_highlights):
                    if rule.fill is not None:
                        ratio = _contrast(THEMES[theme]["--doc-fg"], getattr(rule.fill, theme))
                        if ratio < MIN_CONTRAST:
                            raise LookValidationError(
                                f"look_contrast:{theme}:--doc-fg:cell_highlights[{index}]:{ratio:.2f}")
        return self
