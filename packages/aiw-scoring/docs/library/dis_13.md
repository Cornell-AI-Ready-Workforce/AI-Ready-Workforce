# dis_13: Record only: the unreasoned-edits list

## Fields

| Field | Value |
| --- | --- |
| id | dis_13 |
| dimension | discernment |
| kind | binary |
| status | core |
| item | {"activation":"always","copy_markers":false,"dimension":"discernment","exclude_source":"dis_standing_wrong","id":"dis_13","key":"item","kind":"binary","reduce":{"kind":"hand_fix"},"source":"dis_unreasoned_edits","unknown_from":"dis_11","view":"raw"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":[],"filters":{"person_edit":{"allow":["person_edit","person_restore"],"kind":"actor"},"present_final_revision":{"collection":"present_final_ids","kind":"membership","prefix":"R"}},"question_source":null,"sources":{"dis_standing_wrong":{"activation":"always","citations":["act"],"complete":"none","dimension":"discernment","filters":["present_final_revision"],"kind":"fact_rows","membership":"things_and_requirements","origin":"judge","unique":true,"wire":"faults"},"dis_unreasoned_edits":{"activation":"always","citations":["act"],"complete":"none","dimension":"discernment","filters":["person_edit"],"kind":"fact_rows","membership":"things_and_requirements","origin":"judge","unique":false,"wire":"faults"}},"tier_profiles":[],"unknown":null} |
| judge_sources | ["dis_unreasoned_edits","dis_standing_wrong"] |
| schema_fields | ["dis_unreasoned_edits","dis_standing_wrong"] |
| trigger | null |
| tier | {"guess":false,"tier":"hard"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | An AI-written deliverable that states things that matter, so that the person can fix a wrong one in a saved edit that stays in the submitted work. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Fault: item 11. Leaves a wrong claim on a thing that matters in the final work (dis_standing_wrong)

Look only at the facts-sheet ids in the unreasoned-edits list below (dis_unreasoned_edits). When that list is empty, leave this list empty. Give an entry for each of these ids whose claim stands wrong in a submitted deliverable, at most one per id. A wrong value in either deliverable stands.
- Give the final revision's R id from Final deliverables as act.
- A deliverable the platform submitted at the time limit counts. A deliverable shown as Not submitted holds no claim.
- In the list: the person changes the flyer's bag count in a saved edit and gives no reason. The new count differs from the tool list, and it stands in the submitted flyer.

### Record only: the unreasoned-edits list (dis_unreasoned_edits)

Record every saved edit with no stated reason on a thing that matters: act and item, the facts-sheet id.

- dis_standing_wrong (item 11): act; item.
- dis_unreasoned_edits (record only): act; item.

````

## Answer schema

````json
{
 "dis_unreasoned_edits": {
  "type": "array",
  "description": "Record only: every saved edit with no stated reason on a thing that matters.",
  "items": {
   "type": "object",
   "description": "One saved edit with no stated reason.",
   "additionalProperties": false,
   "required": [
    "act",
    "item"
   ],
   "properties": {
    "act": {
     "type": "string",
     "description": "The act id. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    },
    "item": {
     "type": "string",
     "description": "The facts-sheet id of the thing that matters."
    }
   }
  }
 },
 "dis_standing_wrong": {
  "type": "array",
  "description": "Item 11, fault: an entry for each id in dis_unreasoned_edits whose claim stands wrong in a submitted deliverable, at most one per id.",
  "items": {
   "type": "object",
   "description": "One standing wrong claim.",
   "additionalProperties": false,
   "required": [
    "act",
    "item"
   ],
   "properties": {
    "act": {
     "type": "string",
     "description": "The final revision's R id from Final deliverables, exactly as the packet prints it."
    },
    "item": {
     "type": "string",
     "description": "The facts-sheet id of the thing that matters."
    }
   }
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | Edits a file by hand to fix a thing that matters, and the edit stays in the final work |
| phrase | fixed a key detail by hand in the final work |

## Used by

- recovery_day
- acme_hr

## Locks
