# del_11: Directs the next piece of work on an AI draft

## Fields

| Field | Value |
| --- | --- |
| id | del_11 |
| dimension | delegation |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"delegation","filters":[],"id":"del_11","kind":"binary","prose":"delegation","reduce":{"kind":"nonempty"},"source":"del_directs_on_draft","tier_policy":"inherit","unknown_policy":"failed_turn"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["del_directs_on_draft"],"filters":{"ai_then_person":{"kind":"relation","rule":"ai_then_person"}},"question_source":"schemas/steps_v6/delegation.txt","sources":{"del_directs_on_draft":{"activation":"always","citations":["ai_act","person_act"],"complete":"none","dimension":"delegation","filters":["ai_then_person"],"kind":"ordered_relation","membership":"none","origin":"judge","unique":false,"wire":"pairs"}},"tier_profiles":["nonempty_failed_turn_inherit"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"first_failed_turn_if_not_passed","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["del_directs_on_draft"] |
| schema_fields | ["del_directs_on_draft"] |
| trigger | null |
| tier | {"guess":false,"tier":"hard"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | Work with a later part, such as a second deliverable or a new section, that uses a specific section, value or decision of an earlier part that the AI drafts. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Item 11. Directs the next piece of work on an AI draft (del_directs_on_draft)

List each pair in which the AI completes a draft or a part of the work (an R entry labelled AI revision, or an AI change), and a later person act directs the next piece of work on it. Give ai_act and person_act. A pair that answers or uses a fact, a problem or an option the AI reported goes to item 10. A restatement ("now write the sign-up form") directs nothing.
- The next piece of work is a part that the draft does not hold yet: a new deliverable, or a new section of the same deliverable. A change to text that the draft holds is rework: it goes in no list of this item.
- List the pair when the person act names a specific section, value or decision of the draft that the next part must use. A request to base the next part on the draft as a whole names none of these: it goes in no list.
- In the list: after the AI drafts the flyer, "Put the flyer's start time and meeting point into the sign-up form."
- In the list: after the AI drafts the flyer, "Add a map section to the flyer that marks its meeting point and route."
- In no list: after the AI drafts the flyer, "Write the sign-up form from the flyer", "attach the flyer to the form", "give the form a short preview of the flyer" or "bring the flyer edits into the form". None names a part of the flyer to use.
- In no list: after the AI drafts the flyer, "Make the headline bigger." It is rework.

- del_acts_on_findings (item 10), del_directs_on_draft (item 11): ai_act; person_act.

````

## Answer schema

````json
{
 "del_directs_on_draft": {
  "type": "array",
  "description": "Item 11: pairs in which the AI completes a draft or a part of the work, and a later person act directs the next piece of work on it: a new deliverable, or a new section of the same deliverable. The person act names a specific section, value or decision of the draft that the next part must use. A change to text that the draft holds is rework and goes in no list. A pair that uses an AI finding goes to item 10.",
  "items": {
   "type": "object",
   "description": "One pair.",
   "additionalProperties": false,
   "required": [
    "ai_act",
    "person_act"
   ],
   "properties": {
    "ai_act": {
     "type": "string",
     "description": "The AI revision or AI change that completes the draft or part. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    },
    "person_act": {
     "type": "string",
     "description": "The person act that directs the next piece of work. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    }
   }
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | Directs the next piece of work on an AI draft |
| phrase | told the AI which part of its draft the next piece of work should use |

## Used by

- recovery_day
- acme_hr

## Locks
