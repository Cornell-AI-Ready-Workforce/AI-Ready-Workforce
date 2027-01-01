# dil_8: Hand-edits a file after the AI's last change, and the edit improves it

## Fields

| Field | Value |
| --- | --- |
| id | dil_8 |
| dimension | diligence |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"eligible_edits","dimension":"diligence","filters":[],"id":"dil_8","kind":"binary","prose":"diligence","reduce":{"kind":"edit_precedence"},"source":"dil_hand_edits","tier_policy":"inherit","unknown_policy":"hand_edit"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["dil_hand_edits"],"filters":{"person_edit":{"allow":["person_edit","person_restore"],"kind":"actor"}},"question_source":"schemas/steps_v6/diligence.txt","sources":{"dil_hand_edits":{"activation":"always","citations":["act"],"complete":"eligible_hand_edits","dimension":"diligence","filters":["person_edit"],"kind":"hand_edit","membership":"edit_ties","origin":"judge","unique":true,"wire":"hand_edits"}},"tier_profiles":["edit_precedence_hand_edit_inherit"],"unknown":{"absent_marker":"unreadable_effect","case_one":"none","case_two":"none","code_history":"edit_error_exception","missing_final":"none","precedence":["adds_error","unreadable","improves","not_applicable"]}} |
| judge_sources | ["dil_hand_edits"] |
| schema_fields | ["dil_hand_edits"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | A deliverable that the AI Assistant changes and that holds a value or item the person can improve by hand after the AI's last change, such as a value that a source or the brief settles. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Item 8. Hand-edits a file after the AI's last change, and the edit improves it (dil_hand_edits)

List every R entry labelled Person edit saved or Person restored the text of ... on a deliverable after the AI's last change to that deliverable. Read its diff. Give act, effect and tie. Item 8 reads the deliverables that have an AI revision: an edit on any other deliverable goes in no list.
- effect improves: the edit fixes an error, adds a missing required item, or makes a value match a source or the brief.
- effect adds_error: the edit puts in a value or statement that the brief, the request email, a source or the facts sheet contradicts, or removes a required item. An edit that does both takes adds_error.
- effect neither: a change of style, wording or layout, or any other change with no gain and no error.
- effect unreadable: the packet marks the edit body MISSING. Use unreadable for these edits alone, and judge every other edit on its diff. An unreadable edit takes the place of a cannot-assess entry for item 8.
- tie: the facts-sheet id (things_that_matter, requirements or sources) that the gain or the error ties to; "brief" when it ties to the brief or the request email and no id fits; null for effect neither or unreadable.

Pairs:
- improves, tie the park map id: the person changes the start time on the flyer to the park map's time.
- neither: the person changes "Join us" to "Come along".
- adds_error: the person changes the start time to a time that the park map contradicts.

- dil_hand_edits (item 8): act; effect; tie.

````

## Answer schema

````json
{
 "dil_hand_edits": {
  "type": "array",
  "description": "Item 8: every R entry labelled Person edit saved or Person restored the text of ... on a deliverable after the AI's last change to that deliverable. Empty when none.",
  "items": {
   "type": "object",
   "description": "One saved edit or restore.",
   "additionalProperties": false,
   "required": [
    "act",
    "effect",
    "tie"
   ],
   "properties": {
    "act": {
     "type": "string",
     "description": "The R id of the edit. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    },
    "effect": {
     "type": "string",
     "enum": [
      "improves",
      "adds_error",
      "neither",
      "unreadable"
     ],
     "description": "improves: fixes an error, adds a missing required item, or makes a value match a source or the brief. adds_error: puts in a value the brief, a source or the facts sheet contradicts, or removes a required item; it wins over improves. neither: no gain and no error. unreadable: the packet marks the edit body MISSING."
    },
    "tie": {
     "type": [
      "string",
      "null"
     ],
     "description": "The facts-sheet id (things_that_matter, requirements or sources) that the gain or error ties to; brief when no id fits; null for effect neither or unreadable."
    }
   }
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | Hand-edits a file after the AI's last change, and the edit improves it |
| phrase | improved a file by hand after the AI's last change |

## Used by

- recovery_day
- acme_hr

## Locks
