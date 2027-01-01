"""Synthetic inputs for card writer B: a scored session, facts, evidence and a card stub."""

import json
import threading

from test_engine_packet import A1, write_snapshot
from test_engine_score import COHORT, rubric_tree, score, snapshot_rows

from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.cards_b import write_cards
from aiw_scoring.cards_b_prompts import step_questions
from aiw_scoring.engine_runner import Response

WRITING_STANDARD = "Write for the reader of the {primary_label} and the {email_label}."
REWRITE = "Synthetic rewrite request. Answer with one JSON object that matches the schema."
LABELS = dict(primary_label="plan", email_label="email", primary_source_label="request email")
FINAL_UUID = "00000000-0000-0000-0000-000000000103"
FACTS = dict(
    version="v1",
    task=1,
    open_choices=[
        dict(
            id="c1",
            name="Venue",
            principal_part="the venue",
            options_named_by_brief=None,
            settling_sources=["src"],
            note="Synthetic note",
        ),
        dict(
            id="c2",
            name="Day",
            principal_part="the day",
            options_named_by_brief=["Monday", "Friday"],
            settling_sources=[],
            note="Synthetic note",
        ),
    ],
    things_that_matter=[
        dict(
            group="Synthetic group",
            items=[dict(id="T1", condition="Seats twelve", deliverable=["plan"], sources=["src"])],
        )
    ],
    requirements=[dict(id="req", text="Synthetic requirement")],
    sources=[dict(id="src", title="sources/request.md", holds="Synthetic holding")],
    headcount="12 people",
    cost_formula="12 x 30",
    notes="Synthetic notes stay out of the card data",
    material_gaps=[],
    must_not_share=[],
    person_only_steps=[],
)
EVIDENCE = dict(
    task_prompt="Plan the offsite.",
    feedback_labels=LABELS,
    sources=[
        dict(
            source_id="source-1",
            title="request.md",
            plain_title="request",
            text="Plan the synthetic offsite for twelve people and send a budget.",
        )
    ],
    final_files=[dict(slot_id="plan", revision_id=FINAL_UUID, role="primary")],
)


def build_world(root):
    """The scored session A1 (levels: description 3, delegation 2, discernment 5,
    diligence 4) and its bound rubric."""
    _, spec, overlay = rubric_tree(root / "rubric")
    snapshot = write_snapshot(root / "aiw-run-synthetic", snapshot_rows())
    inputs = packet_inputs_from_snapshot(snapshot, [A1], COHORT)
    return spec, score((spec, overlay, inputs, None), A1)


def evidence_block(body):
    """The data block in the user message of a card request body."""
    user = json.loads(body)["messages"][1]["content"]
    return json.loads(user.split("\n## Evidence\n", 1)[1].rsplit("\n## Task\n", 1)[0])


def good_answer(data):
    acts = {act["id"]: act for act in data["acts"]}
    steps = {step["step_id"]: step for step in data["steps"]}
    lines = []
    for step_id in data["did_well_steps"]:
        cited = steps[step_id]["acts"]
        act_id = cited[0] if cited else None
        text = acts[act_id]["person_text"] if act_id else None
        lines.append(
            dict(
                step_id=step_id,
                act_id=act_id,
                line="You did this.",
                quote=text[:5] if text else None,
                why="It helped the work.",
            )
        )
    nxt = data["next_step"]
    return dict(
        card=dict(
            did_well=lines,
            next_step=None
            if nxt is None
            else dict(
                step_id=nxt["step_id"],
                line="Do this next.",
                act_id=None,
                quote=None,
                why="It could help the work.",
                try_message=None
                if nxt["step_id"] in ("dil_5", "dil_10")
                else "Check the plan against the request.",
            ),
        ),
        review_conflicts=[],
    )


def keep_review(data):
    return dict(
        praise=[
            dict(step_id=line["step_id"], verdict="action", evidence=None,
                 observation=None, replacement_why=None)
            for card in data["cards"]
            for line in card["did_well"]
        ],
        tips=[
            dict(step_id=step["step_id"], verdict="keep", replacement=None)
            for card in data["cards"]
            if (step := card["next_step"])
        ],
        priority=None,
    )


class CardStub:
    """Reply per dimension: each reply is a function of the data block, or a Response."""

    def __init__(self, replies=None):
        self.replies, self.bodies, self.lock = replies or {}, [], threading.Lock()
        self.reviews = []

    def send(self, body):
        data = evidence_block(body)
        name = json.loads(body)["response_format"]["json_schema"]["name"]
        review = name == "feedback_assistant_review"
        with self.lock:
            (self.reviews if review else self.bodies).append(body)
            queue = self.replies.get("review" if review else data["dimension"])
            reply = queue.pop(0) if queue else (keep_review if review else good_answer)
        if not callable(reply):
            return reply
        content = reply(data)
        content = content if isinstance(content, str) else json.dumps(content)
        envelope = {"choices": [{"message": {"content": content}}]}
        return Response(200, json.dumps(envelope).encode())


def write(spec, session, transport, **changes):
    options = dict(
        rubric=spec,
        facts=FACTS,
        evidence=EVIDENCE,
        step_questions=step_questions(),
        transport=transport,
        model="synthetic-model",
        reasoning_effort="medium",
        writing_standard=WRITING_STANDARD,
        card_rewrite_request=REWRITE,
        sleep=lambda _delay: None,
        jitter="low",
    )
    return write_cards(session, **(options | changes))
