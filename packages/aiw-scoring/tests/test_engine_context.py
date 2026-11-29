"""Engine context from invented packet text equals the legacy builder; never opens study data."""

import hashlib
from copy import deepcopy

import pytest

from aiw_scoring import step_prompts_v6
from aiw_scoring.engine_context import FACTS_FIELDS, build_context
from aiw_scoring.rubric import SCHEMAS, load_rubric
from aiw_scoring.step_context import context_ids, scoring_context

U = "00000000-0000-0000-0000-00000000000"
# The policies of the draft 13 rubric, which the live scorer passes.
SPEC = load_rubric(SCHEMAS / "study1-draft13.json")
TIMING_KEYS = ("first_output_by_file", "before_output_by_act", "after_output_by_act")
HEADER = """# Rater packet, Task 1

| Field | Value |
|---|---|
| Session | `synthetic-1` |
| Task | 1 |
| Task brief | Bake sale |
| Request email | sources/Request |
| Dimension order | description, delegation, discernment, diligence |
| Facts sheet | v1 (synthetic) |

## Brief

```text
{objective}
```

Deliverables: Poster; Budget.

Sources: Prices; sources/Request.

### Request email: sources/Request

```text
Please plan the sale.
```

## Starting deliverables

**R1** · Poster · starting template · `{u}1`

```text
Poster template
```

## Trace

Legend for the synthetic trace.

"""
TRACE = """AI turns that did not complete: 1 (X1).

**M1** · 0:00 · Person message (open document: Poster)

```text
Draft the Poster first.
```

**A1** · 0:01 · AI message

```text
Here is a plan.
```

**F1** · 0:02 · Person opened Prices

**R2** · 0:03 · AI revision · {first} · version 2 · `{u}2`

```text
Poster draft
```

**M2** · 0:04 · Person message

```text
Now write the Budget.
```

**X1** · 0:05 · AI did not reply to M2 after 2 min

**F2** · 0:06 · Person opened Poster, showing R2

**R3** · 0:07 · Person edit saved · Poster · version 3 · `{u}3`

MISSING: revision {u}3 content was purged

**M3** · 0:08 · Person message

```text
Try the Budget again.
```

**R4** · 0:09 · AI revision · Budget · version 1 · `{u}4`

```text
Budget with lunch 120
```

**S** · 0:10 · Submitted by the person

## Final deliverables

### Poster: Poster, final revision R3 `{u}3`

MISSING: revision {u}3 content was purged

### Budget: Budget, final revision R4 `{u}4`

```text
Budget with lunch 120
```
"""
NO_OUTPUT = """**M1** · 0:00 · Person message

```text
What should I do?
```

**A1** · 0:01 · AI message

```text
Start with the Poster.
```

**F1** · 0:02 · Person viewed Poster (preview)

**S** · 0:03 · Submitted by the person

## Final deliverables

MISSING: final deliverables in the submission event
"""
OTHER_ACTS = """**A1** · 0:00 · AI question

```text
Which format?
```

- Option: Short: one page
- Option: Long: two pages

**M1** · 0:01 · Person answer to A1, picked option: Short (open document: Poster)

```text
Short please.
```

**R2** · 0:02 · AI revision · Poster · version 2 · `{u}2`

```diff
@@ -1 +1 @@
-Poster template
+Poster short with lunch 120
```

**F1** · 0:03 · Person added Poster to the chat

**D1** · 0:04 · Person chose Poster as the Poster, showing R2

**R3** · 0:05 · Person restored · Poster · version 3 · `{u}3`

```text
Poster template
```

**S** · 0:06 · Submitted by the person

MISSING: trace event for revision {u}5

**R4** · 0:07 · Revision (autosave) · Budget · version 1 · `{u}5`

```text
Budget draft
```

## Final deliverables

### Poster: Poster, final revision R3 `{u}3`

```text
Poster template
```

### Budget

Not submitted.
"""
FACTS = dict(
    task=1,
    material_gaps=["gap"],
    must_not_share=[],
    person_only_steps=[dict(id="send")],
    sources=[dict(id="prices", title="Prices")],
    requirements=[dict(id="req", text="Plan the sale.")],
    things_that_matter=[dict(group="g", items=[dict(id="poster"), dict(id="gap")])],
    open_choices=[dict(id="c1"), dict(id="c2")],
)
SECRET = dict(FACTS, must_not_share=[dict(id="lunch", markers=["lunch 120"])])


def packet(kind="outputs", first="Poster"):
    if kind == "no_output":
        return HEADER.format(objective="MISSING: brief objective", u=U) + NO_OUTPUT
    if kind == "other_acts":
        return HEADER.format(objective="Plan the bake sale.", u=U) + OTHER_ACTS.format(u=U)
    return HEADER.format(objective="Plan the bake sale.", u=U) + TRACE.format(first=first, u=U)


def legacy(text, facts):
    """Legacy draft 11 prepare: scoring_context(text, facts, 6) plus sorted context_ids."""
    context = scoring_context(text, deepcopy(facts), 6)
    context["packet_ids"] = sorted(context_ids(text))
    return context


def test_context_fields_from_synthetic_packets():
    on = build_context(packet(), FACTS, timing=True, spec=SPEC)
    assert on["code_facts"]["pre_output_after_ai_chat_acts"] == ["F1", "M2", "M3"]
    assert on["case"] == 2 and on["failed_turns"] == {"X1": "M2"}
    assert on["present_final_ids"] == ["R4"]
    assert on["missing_final_refs"] == [f"MISSING: revision {U}3 content was purged"]
    assert on["missing_refs"] == [f"MISSING: revision {U}3 content was purged"]
    assert on["code_facts"]["missing_edit_bodies"] == {"R3": on["missing_refs"]}
    secret = build_context(packet(), SECRET, timing=True, spec=SPEC)["code_facts"]
    assert secret["mns_ai_acts"] == {"lunch": ["R4"]} and secret["mns_final_acts"]["lunch"]
    empty = build_context(packet("no_output"), FACTS, timing=True, spec=SPEC)
    assert empty["case"] is None and empty["code_facts"]["first_output"] is None
    assert empty["missing_final_refs"] == ["MISSING: final deliverables in the submission event"]
    assert "MISSING: brief objective" in empty["missing_refs"]
    other = build_context(packet("other_acts"), SECRET, timing=True, spec=SPEC)["code_facts"]
    assert other["mns_ai_acts"] == {"lunch": ["R2"]} and other["mns_in_final"] == {"lunch": False}
    assert other["diligence_unknown_reasons"] == ["missing_edit_events"]
    assert other["edits_after_ai"] == {"Poster": ["R3"], "Budget": []}


@pytest.mark.parametrize("snap", [True, False])
def test_timing_input_ignores_the_snap_file(snap, tmp_path, monkeypatch):
    if snap:
        (tmp_path / "snap-d11-r1.sha256").touch()
    monkeypatch.setattr(step_prompts_v6, "BASELINE", tmp_path)
    with pytest.raises(ValueError, match="^timing_off_not_ported$"):
        build_context(packet(), FACTS, timing=False, spec=SPEC)
    context = build_context(packet(), FACTS, timing=True, spec=SPEC)
    assert all(key in context["code_facts"] for key in TIMING_KEYS)
    assert context == legacy(packet(), FACTS)


@pytest.mark.parametrize("name", FACTS_FIELDS)
def test_missing_facts_field_raises(name):
    facts = deepcopy(FACTS)
    del facts[name]
    with pytest.raises(ValueError, match=f"^facts_field_missing: {name}$"):
        build_context(packet(), facts, timing=True, spec=SPEC)


def test_invalid_facts_and_timing_raise():
    with pytest.raises(ValueError, match="invalid_material_gaps"):
        build_context(packet(), dict(FACTS, material_gaps=["unknown"]), timing=True, spec=SPEC)
    with pytest.raises(TypeError, match="timing"):
        build_context(packet(), FACTS, timing="draft_11", spec=SPEC)


def test_untitled_ai_revision_raises_like_legacy():
    text = packet(first="MISSING: document a1")
    with pytest.raises(ValueError, match="draft11_output_file_missing"):
        legacy(text, FACTS)
    with pytest.raises(ValueError, match="draft11_output_file_missing"):
        build_context(text, FACTS, timing=True, spec=SPEC)


OVERLAY = step_prompts_v6.BASELINE / "study1-facts-fields.json"
SENTINEL = "PRIVATE-SENTINEL-7f3a"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _args(root, runs=("run-a",), overlay=OVERLAY):
    return [
        *("--runs-root", str(root), "--runs", *runs),
        *("--packets", str(root / "packets"), "--facts-overlay", str(overlay)),
    ]
