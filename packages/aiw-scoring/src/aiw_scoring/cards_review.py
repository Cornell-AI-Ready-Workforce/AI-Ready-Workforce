"""One independent check of the proposed lines, after all card writers finish."""

import json
from copy import deepcopy
from dataclasses import asdict, replace

import fastjsonschema

from aiw_scoring.cards_b_checks import LETTER, answer_json
from aiw_scoring.cards_b_prompts import make_prompt, render_labels, render_prompt
from aiw_scoring.protected_content import source_title

DISCLOSURES = {"dil_5", "dil_10"}
BENEFIT_PREFIX = "This could "
# A requirement can be given before drafting, judged in AI output or checked
# against a source. No move here is a score gate or a hand edit.
CORRECTION_STEPS = {
    "des_6",
    "des_10",
    "des_16",
    "des_20",
    "dis_1",
    "dis_2",
    "dis_4",
    "dis_8",
    "dis_12",
    "dil_1",
    "dil_9",
}


def _items(facts, evidence):
    # Resolve the bound ids before display titles lose paths or file extensions.
    by_title = {row["title"]: row["source_id"] for row in evidence["sources"]}
    sources = {row["id"]: by_title[source_title(row["title"])] for row in facts["sources"]}
    usable = {
        row["source_id"]
        for row in evidence["sources"]
        if row["text"].strip() not in ("", row["title"].strip(), row["plain_title"].strip())
    }
    return [
        dict(
            id=item["id"],
            condition=item["condition"],
            deliverable=item["deliverable"],
            source_ids=[sources[key] for key in item["sources"] if sources[key] in usable],
        )
        for group in facts["things_that_matter"]
        for item in group["items"]
    ]


def _priority_steps(block, rubric):
    current = block["next_step"]
    if current["focus_ref"] or current["step_id"] not in rubric.tiers:
        return []
    return [
        row["step_id"]
        for row in block["steps"]
        if row["answer"] == "no"
        and row["step_id"] in CORRECTION_STEPS
        and row["step_id"] in rubric.tiers
    ]


def _review_act(act, changes):
    if act["kind"] != "ai_revision" or act["id"] not in changes:
        return act
    # Keep separate edits separate. With an unavailable parent the file is
    # visible, but there are no additions we can attribute to this revision.
    parts = changes[act["id"]]["added"] if act["added"] is not None else []
    return dict(act, added=parts)


def review_input(cards, data, facts, evidence, rubric, changes):
    drafts = []
    for dim, card in cards.items():
        block = data[dim]
        selected = set(block["did_well_steps"])
        step = card.next_step
        tip = None
        if step and step.step_id not in DISCLOSURES:
            selected.add(step.step_id)
            tip = dict(
                **asdict(step),
                focus_ref=block["next_step"]["focus_ref"],
                priority_steps=_priority_steps(block, rubric),
            )
            selected.update(tip["priority_steps"])
        if selected:
            drafts.append(
                dict(
                    dimension=dim,
                    did_well=[asdict(line) for line in card.did_well],
                    next_step=tip,
                    steps=[row for row in block["steps"] if row["step_id"] in selected],
                )
            )
    if not drafts:
        return None
    base = next(iter(data.values()))
    shared = ("task_prompt", "feedback_labels", "first_ai_output", "sources", "final_files")
    return {
        **{key: base[key] for key in shared},
        "acts": [_review_act(act, changes) for act in base["acts"]],
        "facts": dict(base["facts"], things_that_matter=_items(facts, evidence)),
        "cards": drafts,
    }


def _grounded(ref, inputs):
    if not ref:
        return False
    item = next(
        (v for v in inputs["facts"]["things_that_matter"] if v["id"] == ref["item_id"]), None
    )
    if (
        not item
        or ref["slot_id"] not in item["deliverable"]
        or ref["source_id"] not in item["source_ids"]
    ):
        return False
    source = next(row for row in inputs["sources"] if row["source_id"] == ref["source_id"])
    final = next((row for row in inputs["final_files"] if row["slot_id"] == ref["slot_id"]), None)
    if (
        not final
        or not final["text"].strip()
        or source.get("must_not_share_with_ai")
        or not ref["source_quote"].strip()
        or ref["source_quote"] not in source["text"]
    ):
        return False
    missing = ref.get("missing_literal")
    if missing is None:
        return bool(ref["file_quotes"]) and all(
            quote.strip() and quote in final["text"] for quote in ref["file_quotes"]
        )

    # Only literal requirements can have negative evidence. Ignore typography.
    def normalized(text):
        return "".join(ch for ch in text.casefold() if ch.isalnum())

    return bool(
        not ref["file_quotes"]
        and normalized(missing)
        and missing in ref["source_quote"]
        and normalized(missing) not in normalized(final["text"])
    )


def _observed(ref, action, inputs):
    """A file shows its submitted state. An AI reply can show only a later response."""
    if not ref or not ref["exact_span"].strip():
        return False
    record, span = ref["record_id"], ref["exact_span"]
    for final in inputs["final_files"]:
        if final["slot_id"] == record:
            return span in final["text"]
    after = False
    for act in inputs["acts"]:
        if act["id"] == record:
            if not after or act["kind"] not in (
                "ai_message", "ai_question", "ai_change", "ai_revision"
            ):
                return False
            if act["kind"] == "ai_revision" and act["added"] is not None:
                return any(span in part for part in act["added"])
            return span in (act["text"] or "")
        if act["id"] == action:
            after = True
    return False


def _review_error(answer, inputs):
    praise = {
        line["step_id"]: line["act_id"] for draft in inputs["cards"] for line in draft["did_well"]
    }
    tips = {line["step_id"]: line for draft in inputs["cards"] if (line := draft["next_step"])}
    for key, expected in (("praise", praise), ("tips", tips)):
        if sorted(row["step_id"] for row in answer[key]) != sorted(expected):
            return "coverage"
    for row in answer["praise"]:
        if row["verdict"] in ("verified", "contradicted"):
            if not _grounded(row["evidence"], inputs):
                return "evidence"
        elif row["evidence"] is not None:
            return "evidence"
        if row["verdict"] == "observed":
            if not _observed(row["observation"], praise[row["step_id"]], inputs):
                return "evidence"
        elif row["observation"] is not None:
            return "evidence"
        # Limit a rewritten reason to the benefit form. The reviewer checks its meaning.
        reason = row["replacement_why"]
        if reason is not None and (
            row["verdict"] != "action"
            or not reason.startswith(BENEFIT_PREFIX)
            or not LETTER.search(reason, len(BENEFIT_PREFIX))
        ):
            return "replacement"
    for row in answer["tips"]:
        if (row["verdict"] == "replace") != (row["replacement"] is not None):
            return "replacement"
    return None


def _priority(priority, inputs, tips):
    """Bind the single finding to one selected card, even for a step change."""
    target = priority["step_id"]
    options = [
        row
        for draft in inputs["cards"]
        if (row := draft["next_step"]) and target in row["priority_steps"]
    ]
    if len(options) != 1 or not _grounded(priority["evidence"], inputs):
        return None
    original = options[0]["step_id"]
    decision = tips[original]["verdict"]
    if decision == "omit" or (target != original and decision != "replace"):
        return None
    return original, target


def _apply(cards, answer, data, inputs, validate_card):
    keep = {
        row["step_id"]
        for row in answer["praise"]
        if row["verdict"] in ("action", "observed", "verified")
    }
    reasons = {
        row["step_id"]: row["replacement_why"]
        for row in answer["praise"]
        if row["replacement_why"] is not None
    }
    tips = {row["step_id"]: row for row in answer["tips"]}
    original = target = None
    if answer["priority"]:
        selection = _priority(answer["priority"], inputs, tips)
        if not selection:
            return None, [dict(field="review", error="priority")]
        original, target = selection
    result = {}
    for dim, card in cards.items():
        # Validate edits before filtering omissions. The writer contract requires
        # the original praise IDs and a tip even when review will withhold it.
        lines = tuple(
            replace(line, why=reasons[line.step_id]) if line.step_id in reasons else line
            for line in card.did_well
        )
        step = card.next_step
        decision = tips.get(step.step_id) if step else None
        block = data[dim]
        if decision and decision["replacement"]:
            selected = target if step.step_id == original else step.step_id
            step = replace(
                step, step_id=selected, act_id=None, quote=None, **decision["replacement"]
            )
            if selected != decision["step_id"]:
                block = dict(block, next_step=dict(step_id=selected, focus_ref=None))
        if lines != card.did_well or step != card.next_step:
            proposed = dict(
                did_well=[asdict(line) for line in lines],
                next_step=asdict(step) if step else None,
            )
            if not validate_card(json.dumps(dict(card=proposed, review_conflicts=[])), block):
                return None, [dict(field="review", error="replacement")]
        if decision and decision["verdict"] == "omit":
            step = None
        praise = tuple(line for line in lines if line.step_id in keep)
        result[dim] = replace(
            card,
            did_well=praise,
            next_step=step,
            rewritten=card.rewritten or praise != card.did_well or step != card.next_step,
        )
    return (result, target), []


def make_review(cards, data, facts, evidence, rubric, prompts, standard, check_card, *, changes):
    inputs = review_input(cards, data, facts, evidence, rubric, changes)
    if inputs is None:
        return None
    schema = prompts.review_schema
    check = fastjsonschema.compile(deepcopy(schema), use_default=False)

    def validate_card(raw, block):
        _, errors = check_card(raw, block, make_prompt(block, prompts, standard)["validate"])
        return not errors

    def validate(content):
        try:
            answer = answer_json(content)
            check(answer)
        except ValueError:
            return None, [dict(field="review", error="invalid_json_or_shape")]
        error = _review_error(answer, inputs)
        if error:
            return None, [dict(field="review", error=error)]
        return _apply(cards, answer, data, inputs, validate_card)

    system = render_labels(prompts.review_rules + "\n" + standard, inputs["feedback_labels"])
    user = render_prompt("", inputs, prompts.review_request)
    return dict(schema=schema, system=system, user=user, validate=validate)
