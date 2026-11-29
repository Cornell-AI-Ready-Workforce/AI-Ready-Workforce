from __future__ import annotations

from html.parser import HTMLParser

import pytest

from app.services.email_templates import (
    EmailTemplateError,
    render_email_template,
)


class _HTMLSanityParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []

    def handle_starttag(
        self,
        tag: str,
        _attrs: list[tuple[str, str | None]],
    ) -> None:
        self.tags.append(tag)


@pytest.mark.parametrize("template_name", ["assessment_invite", "org_invite"])
def test_email_template_html_is_sane_and_has_no_placeholders(
    template_name: str,
) -> None:
    variables = {
        "participant_label": "Candidate One",
        "staff_label": "Teammate One",
        "launch_url": "https://workforce.example.test/assessment/start?token=abc",
        "accept_url": "https://workforce.example.test/invites/accept?token=xyz",
        "expiry": "July 31, 2026 at 5:00 PM UTC",
        "org_name": "Acme Analytics",
        "product_name": "AI-Ready Workforce",
    }

    rendered = render_email_template(template_name, variables)
    parser = _HTMLSanityParser()
    parser.feed(rendered.html)
    parser.close()

    assert rendered.html.lower().startswith("<!doctype html>")
    assert parser.tags.count("html") == 1
    assert parser.tags.count("body") == 1
    assert "<a " in rendered.html
    assert "{{" not in rendered.html
    assert "}}" not in rendered.html
    assert "{{" not in rendered.text
    assert "}}" not in rendered.text


def test_assessment_label_markup_is_escaped_only_in_html() -> None:
    participant_label = "<script>alert(1)</script>"

    rendered = render_email_template(
        "assessment_invite",
        {
            "participant_label": participant_label,
            "launch_url": (
                "https://workforce.example.test/assessment/start?token=abc"
            ),
            "expiry": "July 31, 2026 at 5:00 PM UTC",
            "org_name": "Acme Analytics",
            "product_name": "AI-Ready Workforce",
        },
    )

    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered.html
    assert participant_label not in rendered.html
    assert participant_label in rendered.text


def test_email_template_rendering_fails_closed_on_missing_variable() -> None:
    with pytest.raises(
        EmailTemplateError,
        match="assessment_invite.*missing.*expiry",
    ):
        render_email_template(
            "assessment_invite",
            {
                "participant_label": "Candidate One",
                "launch_url": (
                    "https://workforce.example.test/assessment/start?token=abc"
                ),
                "org_name": "Acme Analytics",
                "product_name": "AI-Ready Workforce",
            },
        )


def test_email_template_rendering_fails_closed_on_empty_variable() -> None:
    with pytest.raises(
        EmailTemplateError,
        match="org_invite.*empty.*staff_label",
    ):
        render_email_template(
            "org_invite",
            {
                "staff_label": "  ",
                "accept_url": (
                    "https://workforce.example.test/invites/accept?token=xyz"
                ),
                "expiry": "July 31, 2026 at 5:00 PM UTC",
                "org_name": "Acme Analytics",
                "product_name": "AI-Ready Workforce",
            },
        )


def test_email_template_rendering_rejects_unknown_template() -> None:
    with pytest.raises(EmailTemplateError, match="unknown email template"):
        render_email_template("password_reset", {})
