"""Build the writer's evidence and select steps for one skill.

The package uses rating_packet and adapts cards_demo_data.py to avoid a
dependency on the lab. Each cell supplies items, graded steps, disclosures
and faults that limited the level (L521). S10 decisions P1 to P7 set the
selection rules. Omit tiers, raw answers, certainty and confidence.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace

from aiw_scoring.cards_b_diff import changed_words, diff_spans, retained_phrases
from aiw_scoring.cards_b_prompts import CardsError, render_labels
from aiw_scoring.feedback_constraints import (
    check_praise_acts,
    feedback_step_constraints,
    praise_citations,
)
from aiw_scoring.protected_content import feedback_sources, source_title
from aiw_scoring.rating_packet import ENTRY, MISSING, blocks, first_ai_output, parse_packet

DATA_VERSION = "feedback_steps_d13_b1"
EVIDENCE_KEYS = frozenset({"task_prompt", "feedback_labels", "sources", "final_files"})
SOURCE_KEYS = frozenset({"source_id", "title", "plain_title", "text"})
# A final file text comes from the packet body of its revision, never from the caller.
FINAL_KEYS = frozenset({"slot_id", "revision_id", "role"})
STATUSES = ("yes", "no", "cannot_assess", "not_applicable")
TIER_RANK = {"hard": 0, "medium": 1, "easy": 2}
# PICK_RULES chains: raises an issue -> follows through -> closes every issue; opens a final
# file -> opens every final file; asks for a named check -> checks it against a source.
# Owner pick P1 B: the file-opening chain (the easier next step) comes before the source chain.
CHAINS = (("dis_8", "dis_9", "dis_10"), ("dil_6", "dil_7"), ("dil_1", "dil_9"))
# Mirror steps_af_phrases.NESTED_IN because the package cannot import apps/api.
# Starting an issue (dis_8) is a separate achievement, outside the nested pair.
PRAISE_PAIRS = {"dis_9": "dis_10", "dil_6": "dil_7", "dil_1": "dil_9"}
# The LIVE page order (apps/api fluency_framework.FRAMEWORK_SCORED_KEYS), copied on purpose:
# the package does not import apps/api. The top-tip tie-break (owner pick P2 B) reads it.
PAGE_ORDER = ("delegation", "description", "discernment", "diligence")
HAND_EDIT_STEPS = frozenset({"dis_13", "dis_14", "dil_8"})
UUID = re.compile(r"`[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}`")


@dataclass(frozen=True)
class Step:
    step_id: str
    answer: str
    acts: tuple[str, ...]
    tier: str | None  # None for a fault step


def check_evidence(evidence) -> None:
    """The caller-built evidence mapping must have the fixed S10 shape."""
    try:
        ok = (
            isinstance(evidence, Mapping)
            and set(evidence) == EVIDENCE_KEYS
            and isinstance(evidence["task_prompt"], str)
            and bool(evidence["task_prompt"].strip())
            and all(
                set(row) == SOURCE_KEYS and all(isinstance(row[k], str) for k in SOURCE_KEYS)
                for row in evidence["sources"]
            )
            and all(
                set(row) - {"system_set_fields"} == FINAL_KEYS
                and ("system_set_fields" not in row or row["system_set_fields"] == ["from"])
                and all(isinstance(row[k], str) for k in FINAL_KEYS)
                for row in evidence["final_files"]
            )
        )
    except TypeError:
        ok = False
    if not ok:
        raise CardsError("cards_evidence_invalid")
    for rows, key in (
        (evidence["sources"], "source_id"),
        (evidence["sources"], "title"),
        (evidence["final_files"], "slot_id"),
        (evidence["final_files"], "revision_id"),
    ):
        if len({row[key] for row in rows}) != len(rows):
            raise CardsError("cards_evidence_duplicate")
    labels = evidence["feedback_labels"]
    # Each final file's role has its label (L547).
    if not isinstance(labels, Mapping):
        raise CardsError("cards_feedback_labels_invalid")
    missing = next(
        (_label(row) for row in evidence["final_files"] if _label(row) not in labels), None
    )
    if missing is not None:
        raise CardsError(f"cards_feedback_labels_invalid:{missing}")
    render_labels("", labels)


def _label(final_file) -> str:
    """The label key of a final file's role: primary_label for the main deliverable."""
    return final_file["role"] + "_label"


def _file_name(row, evidence):
    return render_labels("the {" + _label(row) + "}", evidence["feedback_labels"])


def affected_files(evidence, revisions, cited) -> dict:
    """Match packet revision acts to submitted files in display order."""
    names = [
        _file_name(row, evidence) for row in evidence["final_files"]
        if revisions.get(row["revision_id"]) in cited
    ]
    return {"affected_files": names} if names else {}


def is_person(act) -> bool:
    """B_DEFS: an M, P or F act, an R act of kind person_edit, or the S act."""
    head = act["id"][0]
    return head in "MPF" or act["id"] == "S" or (head == "R" and act["kind"] == "person_edit")


def _act(act_id, time, kind, header, body, body_kind):
    act = dict(
        id=act_id,
        time=time,
        kind=kind,
        header=header,
        text=None,
        added=None,
        removed=None,
        person_text=None,
    )
    if body_kind == "diff":
        lines = body.splitlines()
        act["added"] = "\n".join(line[1:] for line in lines if line.startswith("+"))
        act["removed"] = "\n".join(line[1:] for line in lines if line.startswith("-"))
    elif body_kind == "text":
        act["text"] = body
    elif body is not None:
        raise CardsError("cards_packet_body_kind")
    if kind in ("person_message", "person_answer"):
        act["person_text"] = act["text"]
    elif kind == "person_edit":
        act["person_text"] = (
            changed_words(body.splitlines()) if body_kind == "diff" else act["text"]
        )
    return act


def parse_acts(packet_text: str, evidence):
    """Return acts, final text and revision by file, and diff spans for validation only."""
    try:
        parsed = parse_packet(packet_text)
        packet_blocks = blocks(packet_text)
    except ValueError:
        raise CardsError("cards_packet_invalid") from None
    labels = evidence["feedback_labels"]
    finals = {row["revision_uuid"]: row for row in parsed["final"] if row["revision_uuid"]}
    slots = {row["revision_id"]: row for row in evidence["final_files"]}
    if set(finals) != set(slots):
        raise CardsError("cards_final_files_mismatch")
    final_texts = {}
    for revision, row in slots.items():
        body = finals[revision]["body"]
        if body is None or body.startswith(MISSING):
            raise CardsError("cards_final_file_missing")
        final_texts[row["slot_id"]] = (body, finals[revision]["revision_id"])
    names = {"sources/" + row["title"]: row["plain_title"] for row in evidence["sources"]}
    for revision, row in slots.items():
        label = "the {" + _label(row) + "}"
        names[finals[revision]["title"]] = render_labels(label, labels)
    pattern = re.compile(
        "(?:"
        + "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
        + r")(?![\w./-])"
    )

    def document_names(text):
        text = pattern.sub(lambda match: names[match[0]], text) if names else text
        return UUID.sub("", text.replace("outputs/", "")).rstrip(" ·")

    headers, section = {}, None
    for block in packet_blocks:
        line = block["text"] if block["type"] == "line" else None
        if line is not None and line.startswith("## "):
            section = line[3:].strip().lower()
            continue
        match = line and section in ("starting deliverables", "trace") and ENTRY.match(line)
        if match and match[1] != "?":
            if match[1] in headers:
                raise CardsError("cards_packet_duplicate_act")
            headers[match[1]] = match[2]
    acts = [
        _act(
            row["id"],
            None,
            "starting_template",
            document_names(headers[row["id"]]),
            row["body"],
            None if row["body"] is None else "text",
        )
        for row in parsed["starting"]
    ]
    changes = {}
    for row in parsed["trace"]:
        if row["id"] == "?":
            continue
        # rating_packet._entry splits the same header line: time, then the rest.
        header = headers[row["id"]].partition(" · ")[2]
        if row["body_kind"] == "diff":
            changes[row["id"]] = diff_spans(row["body"])
        acts.append(
            _act(
                row["id"],
                row["time"],
                row["kind"],
                document_names(header),
                row["body"],
                row["body_kind"],
            )
        )
        # A diff against an unavailable parent shows the whole file as new.
        if row["body_kind"] == "diff" and any(
            note.startswith("MISSING: parent ") for note in row["notes"]
        ):
            acts[-1].update(text=acts[-1]["added"], added=None, removed=None, person_text=None)
        elif row["body_kind"] == "diff" and acts[-1]["person_text"]:
            changes[row["id"]]["retained"] = retained_phrases(row["body"].splitlines())
    if not acts:
        raise CardsError("cards_packet_invalid")
    return acts, final_texts, changes


def display_facts(facts, evidence, calc_fields) -> dict:
    """The facts the card may name; source ids become plain titles."""
    titles = {row["title"]: row["plain_title"] for row in evidence["sources"]}
    try:
        plain = {
            row["id"]: titles[source_title(row["title"])] for row in facts["sources"]
        }
        choices = [
            {key: row[key] for key in ("id", "name", "principal_part", "options_named_by_brief")}
            | {"settling_sources": [plain[x] for x in row["settling_sources"]]}
            for row in facts["open_choices"]
        ]
        groups = [
            {
                "group": group["group"],
                "items": [
                    {key: item[key] for key in ("id", "condition")}
                    | {"sources": [plain[x] for x in item["sources"]]}
                    | {"deliverable": item["deliverable"]}
                    for item in group["items"]
                ],
            }
            for group in facts["things_that_matter"]
        ]
        requirements = [{key: row[key] for key in ("id", "text")} for row in facts["requirements"]]
        result = dict(open_choices=choices, things_that_matter=groups, requirements=requirements)
        calcs = {name: facts[name] for name in calc_fields}
    except KeyError, TypeError, AttributeError:
        raise CardsError("cards_facts_invalid") from None
    if set(calcs) & set(result) or any(not isinstance(value, str) for value in calcs.values()):
        raise CardsError("cards_facts_invalid")
    return result | calcs


def check_ids(acts, evidence, facts_block) -> None:
    """A review_conflicts span names its text by id: act ids, source ids, final-file slot
    ids and facts ids (open choices, things that matter, requirements, calculation fields)
    must all differ."""
    lists = ("open_choices", "things_that_matter", "requirements")
    ids = [act["id"] for act in acts]
    ids += [row["source_id"] for row in evidence["sources"]]
    ids += [row["slot_id"] for row in evidence["final_files"]]
    ids += [row["id"] for row in facts_block["open_choices"]]
    ids += [item["id"] for group in facts_block["things_that_matter"] for item in group["items"]]
    ids += [row["id"] for row in facts_block["requirements"]]
    ids += [key for key in facts_block if key not in lists]
    if len(set(ids)) != len(ids):
        raise CardsError("cards_id_collision")


def card_steps(cell, tiers) -> list[Step]:
    """Binary and graded steps, then confirmed sharing and level-limiting faults.

    Confirmed privacy faults apply at any level. Owner pick P3 A: each fault reads as a step
    with answer no (cannot_assess for an unknown leak). Not-applicable steps are left out.
    """
    if "card_steps" in cell:
        return [Step(row["step_id"], row["answer"], tuple(row["acts"]), row["tier"])
                for row in cell["card_steps"]]
    rows = []
    try:
        for item in cell["items"]:
            if item.get("kind") == "graded":
                rows += [
                    Step(step, status, tuple(item["acts"]), tiers[step]["tier"])
                    for step, status in item["steps"].items()
                ]
            else:
                rows.append(Step(item["id"], item["status"], tuple(item["acts"]), item["tier"]))
        # Only the selected sharing gate can confirm a disclosure. Its coaching applies
        # even below level 5, where it cannot reduce the score.
        if cell["faults"].get("dil_10") is True:
            rows.append(Step("dil_10", "no", tuple(cell["gates"]["dil_10"]["acts"]), None))
        for fault in cell["reasons"]:
            if fault != "dil_10" and fault in cell["faults"]:
                rows.append(Step(fault, "no", tuple(cell["gates"][fault]["acts"]), None))
        if cell.get("leak") is True or "leak_cap" in cell["reasons"]:
            answer = "no" if cell["leak"] is True else "cannot_assess"
            rows.append(Step("dil_5", answer, tuple(cell["gates"]["dil_5"]["acts"]), None))
        rows = [replace(row, acts=praise_citations(row, cell)) for row in rows]
    except KeyError, TypeError, AttributeError:
        raise CardsError("cards_cell_invalid") from None
    if any(
        row.answer not in STATUSES or (row.tier is not None and row.tier not in TIER_RANK)
        for row in rows
    ):
        raise CardsError("cards_cell_invalid")
    return [row for row in rows if row.answer != "not_applicable"]


def _tier_rank(step: Step) -> int:
    assert step.tier is not None
    return TIER_RANK[step.tier]


def pick_did_well(steps: list[Step]) -> list[str]:
    """Pick up to three credited steps, hardest first, in rubric order within each tier."""
    yes = [step for step in steps if step.answer == "yes" and step.tier is not None]
    ranked = [step.step_id for step in sorted(yes, key=_tier_rank)]
    acts = {step.step_id: set(step.acts) for step in yes}
    # With more than one act the writer can cite a different example for each line.
    nested = {
        weak: strong
        for weak, strong in PRAISE_PAIRS.items()
        if weak in acts and len(acts[weak]) == 1 and acts[weak] == acts.get(strong)
    }
    # Reserve each pair's first slot for its stronger step, then display in rubric rank.
    picked = list(dict.fromkeys(nested.get(key, key) for key in ranked))[:3]
    return sorted(picked, key=ranked.index)


def pick_next_step(steps: list[Step], *, any_time: bool) -> str | None:
    """A confirmed disclosure or level-limiting fault, then the next step on a started chain,
    then the easiest miss. Only medium any-time Description tips override rubric order."""
    faults = [step.step_id for step in steps if step.tier is None and step.answer == "no"]
    for priority in ("dil_10", "dil_5"):
        if priority in faults:
            return priority
    if faults:
        return faults[0]
    answers = {step.step_id: step.answer for step in steps}
    for chain in CHAINS:
        for earlier, later in zip(chain, chain[1:], strict=False):
            if answers.get(earlier) == "yes" and answers.get(later) == "no":
                return later
    missed = [
        step for step in steps
        if step.answer == "no" and step.tier is not None and step.step_id not in HAND_EDIT_STEPS
    ]
    if not missed:
        return None
    first = max(missed, key=_tier_rank)
    priority = ("des_16", "des_20", "des_6", "des_3")
    if any_time and first.tier == "medium" and first.step_id in priority:
        medium = {step.step_id for step in missed if step.tier == "medium"}
        return next(key for key in priority if key in medium)
    return first.step_id


def focus_ref(step_id, cell, facts) -> str | None:
    """Owner pick P6 A: the item or decision a next step is about: an open choice with no
    decision and no handoff for del_6 and del_9; the first open issue for dis_9 and dis_10;
    else null."""
    if "card_focus_refs" in cell:
        return cell["card_focus_refs"].get(step_id)
    try:
        joined = cell["joined_answer"]
        if step_id in ("del_6", "del_9"):
            left = {
                row["id"]
                for row in joined["del_choices"]
                if not row["decided_by"] and not row["handed_with_basis"]
            }
            return next((row["id"] for row in facts["open_choices"] if row["id"] in left), None)
        if step_id in ("dis_9", "dis_10"):
            issues = joined.get("dis_issues", [])
            return next((row["item"] for row in issues if row["closed_by"] == "open"), None)
    except KeyError, TypeError:
        raise CardsError("cards_cell_invalid") from None
    return None


def top_tip(
    levels: Mapping, next_steps: Mapping, faults: Mapping, *, prefer_practice: bool = False,
) -> str | None:
    """Privacy first. Within a priority group, use level, fault and page order."""
    if next_steps.get("diligence") in ("dil_10", "dil_5"):
        return "diligence"
    named = [dim for dim in PAGE_ORDER if next_steps.get(dim) is not None]
    if prefer_practice:
        # Reassigning a failed step requires an AI failure on the next task.
        named = (
            [dim for dim in named if faults[dim]]
            or [dim for dim in named if next_steps[dim] != "del_5"]
            or named
        )
    return min(named, key=lambda dim: (levels[dim], not faults[dim])) if named else None


def make_data(
    dimension, cell, *, acts, final_texts, facts_block, evidence, questions, rubric, facts,
):
    """One skill and its selected steps."""
    steps = card_steps(cell, rubric.tiers)
    known = {act["id"] for act in acts}
    people = {act["id"] for act in acts if is_person(act)}
    if any(act not in known for step in steps for act in step.acts):
        raise CardsError("cards_step_act_unknown")
    if any(step.step_id not in questions for step in steps):
        raise CardsError("cards_question_missing")
    next_id = pick_next_step(steps, any_time=rubric.description_any_time)
    next_step = None
    if next_id:
        next_step = dict(step_id=next_id, focus_ref=focus_ref(next_id, cell, facts))
        if next_id == "dil_5":
            cited = next(step.acts for step in steps if step.step_id == next_id)
            revisions = {
                row["revision_id"]: final_texts[row["slot_id"]][1]
                for row in evidence["final_files"]
            }
            next_step.update(affected_files(evidence, revisions, cited))
    check_acts = check_praise_acts(steps, acts)
    # Compare exactly the person actions that the writer may cite.
    visible = [
        replace(step, acts=tuple(
            ref for ref in dict.fromkeys(check_acts.get(step.step_id, step.acts)) if ref in people
        ))
        for step in steps
    ]
    praise = [s for s in visible if s.step_id not in check_acts or s.acts]
    return dict(
        version=DATA_VERSION,
        dimension=dimension,
        task_prompt=evidence["task_prompt"],
        feedback_labels=dict(evidence["feedback_labels"]),
        level=cell["level"],
        steps=[
            dict(
                step_id=step.step_id,
                question=questions[step.step_id],
                answer=step.answer,
                acts=list(step.acts),
                **feedback_step_constraints(step.step_id, facts, rubric=rubric),
            )
            for step in visible
        ],
        did_well_steps=pick_did_well(praise),
        next_step=next_step,
        first_ai_output=first_ai_output(acts),
        acts=acts,
        facts=facts_block,
        sources=[
            {key: value for key, value in row.items() if key != "title"}
            for row in feedback_sources(evidence["sources"], facts)
        ],
        final_files=[
            dict(
                slot_id=row["slot_id"],
                name=_file_name(row, evidence),
                text=final_texts[row["slot_id"]][0],
                **(
                    {"system_set_fields": row["system_set_fields"]}
                    if "system_set_fields" in row else {}
                ),
            )
            for row in evidence["final_files"]
        ],
    )
