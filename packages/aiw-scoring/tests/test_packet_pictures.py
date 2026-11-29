"""Charts and images in the packet as marked lines (S11 Goal 3), one session per form."""

from datetime import timedelta

import pytest
from test_packets import START, event, render, trace

from aiw_scoring.deck_text import deck_lines
from aiw_scoring.packet_pictures import text_lines
from aiw_scoring.packets import content_lines

DECK = dict(content_mode="deck_html_v1")
HTML = dict(path="sources/Request.html")


def fenced_lines(text, after):
    """The lines of the first fenced block after the heading ``after``."""
    body = text[text.index(after) :]
    start = body.index("```text\n") + len("```text\n")
    return body[start : body.index("\n```", start)].split("\n")


def test_a_deck_figure_and_deck_pictures_are_marked_lines():
    synthetic = trace()
    synthetic.revisions["bbbb"].update(
        metadata=DECK,
        content=(
            '<section data-slide="1"><h1>Results</h1>'
            "<figure><figcaption>Revenue<br>by quarter</figcaption></figure>"
            "<figure></figure><p>After</p></section>"
            '<section data-slide="2"><img alt="Logo">'
            "<svg><title>Sites</title><text>North</text><text>12</text></svg>"
            "<canvas></canvas></section>"
        ),
    )
    text, _ = render(synthetic)
    assert fenced_lines(text, "**R1**") == [
        "## Slide 1",
        "### Results",
        "[Image: Revenue by quarter]",
        "[Image: no text]",
        "After",
        "## Slide 2",
        "[Image: Logo]",
        "[Chart: Sites] North; 12",
        "[Chart: no text]",
    ]


HTML_SOURCE = (
    "<h1>Headcount</h1>\n"
    '<p>See <img alt="Site map" src="data:image/png;base64,AAAA"> here.</p>\n'
    '<img src="data:image/png;base64,BBBB">\n'
    '<svg role="img"><title>Staff by site</title><desc>Bar chart</desc>\n'
    "  <text>North</text><text>12</text><style>text { fill: red }</style>\n"
    "</svg>\n"
    '<svg width="10"></svg>\n'
    '<canvas aria-label="Trend">Trend fell 4%</canvas>\n'
    '<div style="width: 40%; background: #333"></div>'
)


def test_pictures_in_an_html_file_are_marked_lines_and_the_rest_stays_raw():
    synthetic = trace()
    synthetic.revisions["aaaa"].update(metadata=HTML, content=HTML_SOURCE)
    text, _ = render(synthetic)
    assert fenced_lines(text, "### Request email: sources/Request") == [
        "<h1>Headcount</h1>",
        "<p>See ",
        "[Image: Site map]",
        " here.</p>",
        "[Image: no text]",
        "[Chart: Staff by site] Bar chart; North; 12",
        "[Chart: no text]",
        "[Chart: Trend] Trend fell 4%",
        '<div style="width: 40%; background: #333"></div>',
    ]


def test_a_person_edit_of_an_image_shows_in_the_diff():
    synthetic = trace(event("artifact_revision_saved", 500, revision_id="cccc"))
    page = dict(path="plan.html")
    synthetic.revisions["bbbb"].update(metadata=page, content='<h1>Plan</h1>\n<img alt="Old">')
    synthetic.revisions["cccc"] = dict(
        revision_id="cccc",
        artifact_id="plan",
        creation_reason="candidate_save",
        metadata=page,
        content='<h1>Plan</h1>\n<img alt="New" src="data:image/png;base64,AAAA">',
        parent_revision_id="bbbb",
        revision_number=2,
        created_at=(START + timedelta(seconds=500)).isoformat(),
    )
    text, _ = render(synthetic)
    assert "```diff\n@@ -1,2 +1,2 @@\n <h1>Plan</h1>\n-[Image: Old]\n+[Image: New]\n```" in text


@pytest.mark.parametrize(
    "metadata",
    [None, {}, dict(path="notes.md"), dict(path="chart.svg"), dict(path="page.html.txt")],
)
def test_other_text_files_stay_raw(metadata):
    # The platform shows these files as text, so the packet shows the markup as text.
    assert content_lines(HTML_SOURCE, metadata) == HTML_SOURCE.split("\n")


def test_chat_text_and_markdown_images_stay_text():
    synthetic = trace()
    synthetic.messages["request"]["body"] = '<img alt="x"> and ![alt](chart.png)'
    synthetic.revisions["bbbb"]["content"] = dict(
        blocks=[dict(block_type="paragraph", text="![Revenue](chart.png)", attributes=None)]
    )
    text, _ = render(synthetic)
    assert '<img alt="x"> and ![alt](chart.png)' in text
    assert fenced_lines(text, "**R1**") == ["![Revenue](chart.png)"]


def test_an_unknown_block_type_still_raises():
    content = dict(blocks=[dict(block_type="chart", text="Revenue", attributes=None)])
    with pytest.raises(ValueError, match="^unknown block type 'chart'$"):
        content_lines(content, {})


def test_a_shell_file_still_fails_loudly():
    # Shell files (docker executor only) are not rendered in S11; they raise as before.
    content = {"encoding": "base64", "data": "iVBORw0KGgo="}
    with pytest.raises(KeyError):
        content_lines(content, dict(path="out/chart.png", source_tool="shell"))


@pytest.mark.parametrize(
    "content,expected",
    [
        ("<p>No pictures</p>\r\n<p>x</p>", ["<p>No pictures</p>\r", "<p>x</p>"]),
        ('<img alt="a"><img alt="b">', ["[Image: a]", "[Image: b]"]),
        ('  <img alt="a">\n<p>x</p>', ["  [Image: a]", "<p>x</p>"]),
        ('<img aria-label=" Floor  plan "/>', ["[Image: Floor plan]"]),
        ('<img alt="" aria-label="">', ["[Image: no text]"]),
        ('<svg aria-label="Dots"/><p>x</p>', ["[Chart: Dots]", "<p>x</p>"]),
        ("<svg><title/>Data</svg>", ["[Chart: no title] Data"]),
        ("<svg><title>T</title><title>U</title></svg>", ["[Chart: T] U"]),
        ('<svg aria-label="T"><title>T</title><text>1</text></svg>', ["[Chart: T] 1"]),
        ('<svg aria-label="T"><title>Other</title></svg>', ["[Chart: T] Other"]),
        # Data text equal to the title stays a point (fix round 1).
        (
            "<svg><title>North</title><text>North</text><text>12</text><text>South</text></svg>",
            ["[Chart: North] North; 12; South"],
        ),
        (
            '<svg aria-label="North"><text>North</text><text>12</text></svg>',
            ["[Chart: North] North; 12"],
        ),
        # An unclosed chart keeps the text after its last tag (fix round 1).
        ("<svg><text>North 12", ["[Chart: no title] North 12"]),
        ("<svg><title>T</title><text>A</text>B", ["[Chart: T] A; B"]),
        ("<svg><text>A</text><script>draw(1)</script></svg>", ["[Chart: no title] A"]),
        (
            "<svg><rect/><g><text>A</text><svg><text>B</text></svg></g></svg>x",
            ["[Chart: no title] A; B", "x"],
        ),
        ('<svg><image href="a.png"/><img alt="inner"></svg>', ["[Chart: no text]"]),
        ("<canvas><p>Fallback</p> text</canvas>", ["[Chart: no title] Fallback; text"]),
        ("<p>x</p>\n<svg><text>A</text>", ["<p>x</p>", "[Chart: no title] A"]),
        (
            "<!-- <img alt=a> --><script>'<img>'</script>",
            ["<!-- <img alt=a> --><script>'<img>'</script>"],
        ),
    ],
)
def test_html_file_rules(content, expected):
    assert text_lines(content, dict(path=" Page.HTM ")) == expected


@pytest.mark.parametrize(
    "content,last",
    [
        ('<section data-slide="1"><figure><figcaption>Cap</figcaption>', "[Image: Cap]"),
        ('<section data-slide="1"><svg><text>A</text>', "[Chart: no title] A"),
        ('<section data-slide="1"><figcaption>Cap</figcaption></section>', "Cap"),
        ('<section data-slide="1"><svg><text>North 12', "[Chart: no title] North 12"),
        (
            '<section data-slide="1"><svg><title>North</title><text>North</text></svg>',
            "[Chart: North] North",
        ),
    ],
)
def test_deck_rules(content, last):
    assert deck_lines(content) == ["## Slide 1", last]
