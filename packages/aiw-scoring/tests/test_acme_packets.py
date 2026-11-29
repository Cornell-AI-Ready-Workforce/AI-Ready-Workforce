"""Synthetic Task 1 evidence in the form the production workspace records it.

Production paths below are relative to apps/api/app/:
- services/source_pack_workspace.py:181-198: deck HTML, email blocks, raw md sources.
- services/source_pack_workspace.py:238-249: seeded deliverable selections.
- services/cowork_brief.py:419-475: candidate selections, including cleared slots.
- repositories/sql_store.py:3455-3516: saved revisions and artifact_revision_saved.
- repositories/sql_store.py:2890-2894,3014-3033: changeset_applied revision references.
- api/v1/endpoints/candidate_workspace.py:243,267-283: candidate/assistant_update opens.
- api/v1/endpoints/sessions.py:869-895: candidate submission and workspace_deliverables.
- services/session_timebox.py:594-620: freeze submission with the selected slots only.
- models/entities.py:1555-1567: exported revision content and metadata column names.
- services/deck_html.py:811-897: slide text, headings, cells, lists and notes.
- services/candidate_workspace_documents.py:77-78,113-125,201-205: email headers/body.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from level_corpus import with_passes

from aiw_scoring.deck_text import deck_diff_lines, deck_lines
from aiw_scoring.engine_context import build_context
from aiw_scoring.evidence_validation import validate_evidence
from aiw_scoring.packets import Trace, render_packet
from aiw_scoring.rubric import SCHEMAS, load_rubric
from aiw_scoring.scoring import derive_score


def test_inserted_slide_does_not_rewrite_later_slide_text():
    def deck(names):
        return "".join(
            f'<section data-slide="{number}"><h2>{name}</h2><p>{name} body</p></section>'
            for number, name in enumerate(names, 1)
        )

    before = deck_lines(deck(["First", "Second", "Third"]))
    after = deck_lines(deck(["First", "Inserted", "Second", "Third"]))
    diff = deck_diff_lines(before, after)
    assert [line for line in diff if line.startswith(("+", "-"))] == [
        "+### Inserted",
        "+Inserted body",
        "+## Slide 3",
        "-## Slide 3",
        "+## Slide 4",
    ]
    for i, line in enumerate(diff):
        if line.startswith("@@"):
            assert diff[i - 1].startswith(" ## Slide ")


def test_deletion_hunk_uses_new_slide_number_after_earlier_slide_removed():
    before = [
        "## Slide 1",
        "### Introduction",
        "Overview",
        "## Slide 2",
        "### Week one",
        "Orientation",
        "## Slide 3",
        "### Week two",
        "Check progress",
        "Meet the team",
        "Remove this line",
        "Review goals",
    ]
    after = before[3:]
    after[0], after[3] = "## Slide 1", "## Slide 2"
    after.remove("Remove this line")

    diff = deck_diff_lines(before, after)
    deletion = diff.index("-Remove this line")
    hunk = max(i for i in range(deletion) if diff[i].startswith("@@"))
    assert diff[hunk - 1] == " ## Slide 2"


@pytest.mark.parametrize(
    "html,expected",
    [
        ("<ul><li>One</li><li>Two</li></ul>", ["- One", "- Two"]),
        (
            "<ol><li>One</li><li>Two</li></ol><ol><li>Again</li></ol>",
            ["1. One", "2. Two", "1. Again"],
        ),
        ("<aside data-notes>Check <em>dates</em>.</aside>", ["Notes: Check dates."]),
        (
            "<h2>Week<br>one</h2><table><tr><td>A|B\\C<br>D</td></tr></table>",
            ["### Week one", r"| A\|B\\C D |"],
        ),
    ],
)
def test_deck_lines_preserve_supported_text(html, expected):
    assert deck_lines(f'<section data-slide="1">{html}</section>') == ["## Slide 1", *expected]


# For output_html_v1 and source_html_v1, the packet uses the same scoring text
# as the app/content/formats/ projections (L553).
HEAD = '<!DOCTYPE html><html lang="en" data-doc-version="1" data-profile="{}"><head><title></title>'
HEAD += "<style>p{{margin:0}}</style></head><body><main data-doc>"
SOURCE = (
    "<!DOCTYPE html><html><head><title>Onboarding policy</title><style>h1{color:red}</style>"
    "</head><body><h1>Week one</h1><p>Complete <b>privacy</b> training first.</p>"
    '<script data-source-data="calendar" type="application/json">{"days": 5}</script>'
    "</body></html>"
)


def html_email(to, subject):
    fields = (
        ("from", "You &lt;you@acme.example&gt;"), ("to", to), ("cc", ""), ("subject", subject),
    )
    header = "".join(f'<p data-field="{f}" data-id="{f}">{value}</p>' for f, value in fields)
    body = '<section data-body><p data-id="p1">Hi Devon,</p></section>'
    return f"{HEAD.format('email')}<header data-email>{header}</header>{body}</main></body></html>"


def html_document(*paragraphs):
    body = "".join(f'<p data-id="p{i}">{text}</p>' for i, text in enumerate(paragraphs, 1))
    return f'{HEAD.format("document")}<h1 data-id="title">Plan</h1>{body}</main></body></html>'


def html_packet(ai_paragraph):
    """A source_html_v1 source, a saved output_html_v1 email and an AI-changed document."""
    brief = dict(title="Onboarding", objective="Prepare the plan and the email.")
    brief.update(primary_source={"label": "Onboarding policy"}, deliverables=[])
    trace = Trace(session={"policy": {"cowork_brief": brief}})
    start = datetime(2026, 11, 9, tzinfo=UTC)
    latest = {}

    def event(kind, actor="system", **payload):
        at = (start + timedelta(seconds=len(trace.events))).isoformat()
        trace.events.append(
            dict(event_type=kind, actor=actor, stream_position=len(trace.events),
                 occurred_at=at, payload=payload)
        )

    def revision(key, title, content, reason, mode="output_html_v1"):
        parent = latest.get(key)
        trace.artifacts[key] = dict(artifact_id=key, title=title, status="active")
        rid = latest[key] = str(UUID(int=len(trace.revisions) + 1))
        trace.revisions[rid] = dict(
            revision_id=rid, artifact_id=key, content=content, parent_revision_id=parent,
            creation_reason=reason, metadata={"content_mode": mode},
            revision_number=trace.revisions[parent]["revision_number"] + 1 if parent else 1,
            created_at=(start + timedelta(seconds=len(trace.events))).isoformat(),
        )
        return rid

    event("session_started")
    revision("policy", "sources/Onboarding policy", SOURCE, "system_seed", "source_html_v1")
    trace.artifacts["policy"]["status"] = "source"
    for key, label in (("plan", "Plan"), ("email", "Email")):
        brief["deliverables"].append(dict(key=key, label=label))
    revision("plan", "outputs/Plan", html_document("Day one: badge."), "import")
    revision("email", "outputs/Email", html_email("", ""), "import")
    saved = revision("email", "outputs/Email", html_email("Devon", "Welcome"), "candidate_save")
    event("artifact_revision_saved", "candidate", artifact_id="email", revision_id=saved)
    ai = revision("plan", "outputs/Plan", html_document("Day one: badge.", ai_paragraph),
                  "changeset_apply")
    trace.changesets["c1"] = {"note": "Added the access step."}
    event("changeset_applied", changeset_id="c1", status="applied",
          revisions=[{"artifact_id": "plan", "revision_id": ai}])
    event("session_submitted", source="candidate_submit", workspace_deliverables=[
        dict(deliverable_key=key, artifact_id=key, revision_id=latest[key])
        for key in ("plan", "email")
    ])
    return render_packet(trace, "synthetic-html", 1, "Diligence", "synthetic", None)[0]


def test_html_revisions_enter_the_packet_as_scoring_text():
    text = html_packet("Badge <strong>photo</strong> at 09:00.")
    assert "<" not in text.replace("<you@acme.example>", "")
    assert "data-id" not in text and "margin" not in text and "color:red" not in text
    assert "# Onboarding policy\n\nWeek one\n\nComplete privacy training first." in text
    assert '## calendar\n\n```json\n{\n"days": 5\n}\n```' in text
    assert "@@ -1,4 +1,4 @@\n From: You <you@acme.example>\n-To: \n-Subject: \n" in text
    assert "+To: Devon\n+Subject: Welcome\n" in text
    assert "+\n+Badge photo at 09:00.\n```" in text
    assert "### Email: outputs/Email, final revision R3" in text


def test_must_not_share_marker_split_by_inline_tags_is_found():
    text = html_packet("Share the <strong>EXACT</strong> <em>secret</em> with IT.")
    case = with_passes("diligence", 0, True)
    facts = dict(case["facts"], material_gaps=["gap_format"])
    facts["things_that_matter"] = [dict(id="g", items=[dict(id="T1"), dict(id="gap_format")])]
    facts["must_not_share"] = [dict(id="secret", markers=["EXACT secret"])]
    spec = load_rubric(SCHEMAS / "study1-draft13.json")
    context = build_context(text, facts, timing=True, spec=spec)
    answer, errors = validate_evidence(spec, "diligence", case["answers"]["diligence"], facts,
                                       context)
    assert not errors, errors
    result = derive_score(spec, "diligence", answer, facts, context)
    # dil_4 applies once an AI revision holds the marker; dil_5 sees it in the final plan.
    assert result["item_statuses"]["dil_4"] == "no"
    assert dict(result["gates"]["dil_5"]) == dict(status="yes", acts=["R4"])
