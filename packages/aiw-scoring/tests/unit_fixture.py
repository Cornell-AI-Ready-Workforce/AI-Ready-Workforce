"""Scoring units from package bytes, and one synthetic session scored on a resolved binding."""

import hashlib
import json
from importlib.resources import files

from cards_b_fixture import FINAL_UUID, LABELS, REWRITE, WRITING_STANDARD, CardStub
from draft7_fixture import choice, empty, issue
from test_engine_score import DIMS, Stub

from aiw_scoring.binding_resolution import resolve_binding, shipped_pins
from aiw_scoring.cards_b import write_cards
from aiw_scoring.cards_b_prompts import step_questions
from aiw_scoring.engine_score import check_facts, facts_overlay, score_session
from aiw_scoring.score_versions_chunks import item_names, session_entry

PACKAGE = files("aiw_scoring")
RUBRIC, BINDING = "scenario/study1-draft13.json", "scenario/study1-binding.json"
SHEETS = {task: f"rating/facts-sheet-v1-task{task}.json" for task in (1, 2)}
ENGINE_RUBRIC = "src/aiw_research/schemas/rubrics/study1-draft13.json"
TIERS = "scenario/tiers.json"
NEW_ITEM = "dil_vendor_check"


def text(path):
    """Package file text; read_bytes keeps every byte (read_text would translate newlines)."""
    return PACKAGE.joinpath(path).read_bytes().decode("utf-8")


def sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def package_binding():
    reference = shipped_pins("study1")
    return resolve_binding(
        "study1",
        binding_sha256=reference["binding_sha256"],
        facts_sha256=reference["facts_sha256"],
    )


def recovery_day_files():
    """The Recovery Day unit (plan section 6): the draft 13 rubric, the study1 binding and
    both facts sheets at their pin paths. The overlay and the engine files stay package pins."""
    return {
        RUBRIC: text("schemas/rubrics/study1-draft13.json"),
        BINDING: text("schemas/rubrics/study1-binding.json"),
        **{path: text(path) for path in SHEETS.values()},
    }


def unit_with_tiers(edit_tiers=None, *, item=True):
    """A unit derivation with its own revision, its tiers file and the derive-only item
    NEW_ITEM (a named_basis copy of dil_9), and a binding that names them. Returns files."""
    tiers = json.loads(text("schemas/rubrics/study1-draft13-tiers.json"))
    rubric = json.loads(text("schemas/rubrics/study1-draft13.json"))
    if item:
        tiers[NEW_ITEM] = dict(tier="hard", guess=True)
        dil_9 = next(row for row in rubric["items"] if row["id"] == "dil_9")
        rubric["items"].append(dict(dil_9, id=NEW_ITEM))
    if edit_tiers is not None:
        edit_tiers(tiers)
    tiers_text = json.dumps(tiers, indent=2)
    rubric.update(scenario_id="unit_demo", revision="unit_demo_1")
    rubric["tiers"] = dict(file=TIERS, block="document", sha256=sha(tiers_text))
    binding = json.loads(text("schemas/rubrics/study1-binding.json"))
    source = dict(scenario_id="unit_demo", revision="unit_demo_1", sha256=sha(tiers_text))
    binding.update(scenario_id="unit_demo", rubric_revision="unit_demo_1", tier_source=source)
    for row in binding["facts"]:
        row["approved"]["file"] = f"scenario/facts-task{row['task']}.json"
    return {
        RUBRIC: json.dumps(rubric),
        BINDING: json.dumps(binding),
        TIERS: tiers_text,
        **{f"scenario/facts-task{task}.json": text(path) for task, path in SHEETS.items()},
    }


def answers(facts):
    """Stub answers on the synthetic packet ids and the real facts ids; on Recovery Day
    each dimension reaches test_engine_score.LEVELS."""
    things = [item["id"] for group in facts["things_that_matter"] for item in group["items"]]
    rows = {dim: empty(dim) for dim in DIMS}
    rows["description"].update(
        des_writes=dict(answer="yes", acts=["M1"]), des_goal=["M1"], des_off_topic=[]
    )
    rows["delegation"].update(del_choices=[choice(id="date", decided=["M2"])])
    rows["discernment"].update(
        dis_reasoned=[dict(act="M2")], dis_issues=[issue(item=things[0], raised="M1", closed="M2")]
    )
    rows["diligence"].update(
        dil_hand_edits=[dict(act="R3", effect="improves", tie=things[0])],
        dil_general_checks=[dict(act="F2", basis="people_and_availability_xlsx")],
    )
    return {dim: json.dumps(row) for dim, row in rows.items()}


def evidence(facts):
    """Card writer B evidence with one source per facts sheet source."""
    titles = [row["title"].removeprefix("sources/") for row in facts["sources"]]
    return dict(
        task_prompt="Plan the working session.",
        feedback_labels=LABELS,
        sources=[
            dict(source_id=f"source-{n}", title=title, plain_title=title, text="Synthetic text.")
            for n, title in enumerate(titles, 1)
        ],
        final_files=[dict(slot_id="plan", revision_id=FINAL_UUID, role="primary")],
    )


def score_and_write(resolved, records, task1, questions=None):
    """Score one session through the stub transport, then write its cards through CardStub.

    Returns the SessionScore, the session entry, the card request bodies without their
    random nonce, and the payload."""
    facts = resolved.facts[records.task]
    options = dict(model="synthetic-model", sleep=lambda _delay: None, jitter="low")
    scored = score_session(
        records,
        facts=facts,
        rubric=resolved.rubric,
        scenario_id=resolved.scenario_id,
        transport=Stub(answers(facts)),
        reasoning_effort="high",
        dimension_order=DIMS,
        task1=task1,
        budget=None,
        control=None,
        **options,
    )
    entry = session_entry(
        records.session_id,
        records.task,
        order_rule="hash",
        dimension_order=DIMS,
        packet_sha256=hashlib.sha256(scored.packet.text.encode()).hexdigest(),
        cells=scored.cells,
        names=item_names(resolved.rubric),
    )
    stub = CardStub()
    payload = write_cards(
        scored,
        rubric=resolved.rubric,
        facts=check_facts(resolved.rubric, records.task, facts, facts_overlay(resolved.binding)),
        evidence=evidence(facts),
        step_questions=step_questions() if questions is None else questions,
        transport=stub,
        reasoning_effort="medium",
        writing_standard=WRITING_STANDARD,
        card_rewrite_request=REWRITE,
        max_workers=1,
        **options,
    )
    bodies = [json.loads(body) for body in stub.bodies]
    for body in bodies:
        body["metadata"].pop("nonce")
    return scored, entry, bodies, payload
