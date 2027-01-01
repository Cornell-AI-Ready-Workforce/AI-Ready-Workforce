# del_6: Open choices

## Fields

| Field | Value |
| --- | --- |
| id | del_6 |
| dimension | delegation |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"open_choices","dimension":"delegation","filters":[],"id":"del_6","kind":"binary","prose":"delegation","reduce":{"kind":"any_decided"},"source":"del_choices","tier_policy":"inherit","unknown_policy":"standard"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["del_choices"],"filters":{"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/delegation.coverage.txt","sources":{"del_choices":{"activation":"always","citations":["decided_by","handed_with_basis"],"complete":"none","dimension":"delegation","filters":["person"],"kind":"fact_rows","membership":"open_choices","origin":"judge","unique":true,"wire":"choices"}},"tier_profiles":["any_decided_standard_inherit"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["del_choices"] |
| schema_fields | ["del_choices"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | null |
| chain | null |
| focus | true |
| opportunity_need | An open choice that the person can decide in their own words, in a saved edit, or by a pick among AI options, with the options the brief or the request email names when it names any. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Items 6 and 9. Open choices (del_choices)

Give one entry per open choice on the facts sheet, each id once, with two lists of act ids. Leave a list empty when no act fits it. Code counts the choices: item 6, at least one decided; item 9, at least one handed to the AI with a basis.
- decided_by: the person decides the choice in their own words, in a message or a saved edit, or picks among options the AI offered.
  - A choice with several parts is decided when its principal part is (principal_part on the facts sheet).
  - When the choice has options_named_by_brief on the facts sheet, list a decision here when it picks one of those options. A pick outside them goes in no list. A pick of a brief option counts also when a source rules it out: Deliverable Quality scores that error. A choice with options_named_by_brief null or an empty list follows the lines above.
  - A saved edit that changes the choice decides it, also with no stated reason.
  - Asking the AI for options and then choosing one decides the choice. Telling the AI to keep its recommended option and remove the others is a pick.
  - The AI explains why an option works, and later the person writes the same reasons into a deliverable in an edit. That edit decides the choice when the person had not decided it before.
  - "Yes", "ok" or "continue" to one AI proposal decides nothing, unless the person adds a reason or a change.
- handed_with_basis: the person hands the choice to the AI by name and says what it should rest on. A basis is a source that the message names, or a criterion that picks among the options. A request that the AI check facts so that it can make the choice hands it, with those facts as its basis.

Treat as:
- A limit that the brief or the request email already sets: no basis on its own. An open document that the message does not name: no basis.
- A hold of the choice for the person or a named person: two empty lists. It decides nothing and hands nothing.
- A choice the person leaves to the AI by a restatement or by silence: two empty lists, and no entry in item 12. This holds also when the restatement repeats, in any words, a choice that the brief or the request email names.

Pairs:
- decided_by: the AI offers two meeting points, and the person clicks one.
- decided_by: the person changes the meeting point in the flyer in a saved edit and gives no reason.
- In no list: the brief names the north gate and the boathouse as meeting points, and the person writes "Meet at the pond." A pick of the boathouse counts, also when the park map shows it closed.
- handed_with_basis: "Pick the meeting point with the most shade, from the park map."
- Two empty lists: the AI proposes one meeting point, and the person replies "ok".
- Two empty lists: "I will pick the route myself later; leave it open."

- del_choices (items 6 and 9): id, the open-choice id; decided_by; handed_with_basis.

````

## Answer schema

````json
{
 "del_choices": {
  "type": "array",
  "description": "Items 6 and 9: one entry per open choice on the facts sheet (open_choices), each id once. A hold of the choice for the person or a named person goes in neither list.",
  "items": {
   "type": "object",
   "description": "One open choice.",
   "additionalProperties": false,
   "required": [
    "id",
    "decided_by",
    "handed_with_basis"
   ],
   "properties": {
    "id": {
     "type": "string",
     "description": "The open-choice id from the facts sheet."
    },
    "decided_by": {
     "type": "array",
     "description": "Acts in which the person decides the choice: own words, a pick among AI options, or a saved edit. Empty when none. Each item is an act id.",
     "items": {
      "type": "string",
      "description": "An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
     }
    },
    "handed_with_basis": {
     "type": "array",
     "description": "Acts that hand the choice to the AI by name with a named source or a criterion. Empty when none. Each item is an act id.",
     "items": {
      "type": "string",
      "description": "An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
     }
    }
   }
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | Decides at least one open choice |
| phrase | decided an open choice yourself |

## Used by

- recovery_day
- acme_hr

## Locks
