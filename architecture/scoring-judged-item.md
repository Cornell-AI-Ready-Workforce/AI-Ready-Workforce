# Judged unit items

Status: canonical | Last verified: 2026-11-28 (L720: the old-hash table is the one exception to `reference_hash_mismatch`; L618 Track 4b, D17 and D22: plural forms, push question/heading equality and dimension minimum).

A scoring unit can append a binary judged item to its derivation. The item uses an
existing person act-list source profile and an existing nonempty item policy with
always applicability and activation. Description uses `act_ids_none_person` and
`nonempty_standard_pending_then_majority`. Other dimensions use
`act_rows_none_person`. Existing evidence admission, correction, timing and unknown
policies score the list. A judged item is a scored item of its dimension and counts toward the minimum of 4 scored items per dimension.

## Derivation row

```json
{
  "id": "des_101",
  "dimension": "description",
  "kind": "binary",
  "source": "des_ai_role",
  "profile": "act_ids_none_person",
  "policy": "nonempty_standard_pending_then_majority",
  "judge": {
    "text": {"file": "judge.txt", "block": "document", "sha256": "<sha256>"},
    "field": {"file": "property.json", "block": "document", "sha256": "<sha256>"},
    "output_line": {"file": "output_line.txt", "block": "document", "sha256": "<sha256>"}
  }
}
```

Each digest authenticates the corresponding unit file. `source` names the answer
field. `judge.field` pins the property object alone. The compiler permits these
three unit-file roles. The schema definition is `definitions/judged` in
`derivation.schema.json`.

The authoring fixture's `item.json` is metadata. Its `id`, `dimension` and `kind`
copy to the row. `field` becomes `source`. `files.judge`, `files.property` and
`files.output_line` become the `judge.text`, `judge.field` and `judge.output_line`
pins. The unit writer supplies the existing `profile` and `policy` names and the
file digests. The engine reads the derivation row, not `item.json`.

`library_judged` builds the source and item rows. The ordinary derivation reducer
skips the judged row because normal evidence predicates already scored it.
Snapshot `s1` supplies each dimension's insert points. The Output line and property
follow the last item field and precede `cannot_assess_items`. The answer schema
requires the field and adds the judged id to the cannot-assess enum. Shared prompt
and schema descriptions retain their bytes. Units without judged items retain
their requests.

## Refusals

Item-specific refusals carry the item id as their location.

| Code | Rejected input |
| --- | --- |
| `judged_id` | Wrong dimension prefix, number below 101 or duplicate judged id/number. |
| `judged_item_excluded` | A unit excludes its own judged item. |
| `judged_source_reused` | An existing source name. |
| `judged_field_reused` | A live or retired field, item, record or retired id. |
| `judged_field` | A field outside its dimension prefix or name form. |
| `judged_source_profile` | A source profile outside the dimension's allowed wire. |
| `judged_item_profile` | A policy outside the allowed nonempty/always profiles. |
| `judged_tier_missing` | No tier for the item. Existing tier validation follows. |
| `judged_file_not_unit` | A judge pin outside the unit's files. |
| `judged_text_newline` | Missing or repeated final LF, or a CR. |
| `judged_text_shape` | Invalid body layout, act-paragraph boundary or Output line count. |
| `judged_text_size` | Judge file at least 2,500 UTF-8 bytes. |
| `judged_heading` | Wrong item number or field, missing title or another heading. |
| `judged_output_line` | Output line differs from its wire form. |
| `judged_property_invalid` | Invalid JSON property object or schema. |
| `judged_property_shape` | Property differs from the fixed wire shape. |
| `judged_property_description` | Description lacks its required start or end. |
| `judged_property_size` | Description at least 500 characters. |
| `judged_item_reference` | A singular, list or range reference names an unchosen item in this dimension. |

References in `item <n>` and `items <list>` forms use every number. Lists accept
a comma before `and` or `or`. Ranges accept `to`, `through`, a hyphen or an en dash;
every interior number is checked. A record is not an item reference target.
Existing `reference_hash_mismatch` refuses stale file digests, except an old hash in the
[old-hash table](scoring.md#old-hash-table). Existing unit,
schema and tier checks still apply.

## Card wording

The question and feedback phrase live in the unit's L537 wording file, keyed by
item id. They are not judge pins. The fixture supplies `wording.json` in that
form. `steps_wording.py` merges this row into the API's questions and phrases;
the caller passes questions through `write_cards(step_questions=...)`.
`cards_b.py` has no judged-item wording branch. Wording stays outside the rubric
fingerprint. The push check owns the required wording row, question/heading-title
equality, question and phrase size caps, and wording review.
`engine_api.judged_item_titles` supplies the title parsed from each authenticated
judge heading. The push check compares the question with this title without
normalization and refuses a difference with `scoring_judged_question_mismatch:<item id>`.

The [format guide](../packages/aiw-scoring/docs/judged-item-format.md) supplies the
text rules and wire forms.
