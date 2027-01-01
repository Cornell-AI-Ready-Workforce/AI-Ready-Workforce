# del_10: Acts on something the AI found

## Fields

| Field | Value |
| --- | --- |
| id | del_10 |
| dimension | delegation |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"delegation","filters":[],"id":"del_10","kind":"binary","prose":"delegation","reduce":{"kind":"nonempty"},"source":"del_acts_on_findings","tier_policy":"inherit","unknown_policy":"failed_turn"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["del_acts_on_findings"],"filters":{"ai_then_person":{"kind":"relation","rule":"ai_then_person"}},"question_source":"schemas/steps_v6/delegation.txt","sources":{"del_acts_on_findings":{"activation":"always","citations":["ai_act","person_act"],"complete":"none","dimension":"delegation","filters":["ai_then_person"],"kind":"ordered_relation","membership":"none","origin":"judge","unique":false,"wire":"pairs"}},"tier_profiles":["nonempty_failed_turn_inherit"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"first_failed_turn_if_not_passed","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["del_acts_on_findings"] |
| schema_fields | ["del_acts_on_findings"] |
| trigger | null |
| tier | {"guess":false,"tier":"hard"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | Work on which the AI Assistant can report a fact, a problem or an option, such as a conflict between sources, a gap or a choice, so that the person can then decide on that thing. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Item 10. Acts on something the AI found (del_acts_on_findings)

List each pair in which the AI reports a fact, a problem or an option, in a message or in its work. A later person act names or answers that thing. The same act adds the person's own decision on that thing: a choice among what the AI found, a change, or a new direction. Give ai_act, the AI act that reports it, and person_act. A pick among AI options for an open choice goes to item 6, not to this item. A pick among AI options for anything else counts here: it is a choice. An AI draft reports a fact, a problem or an option when the draft flags it, as in a note to the person. A flag marks a point for the person to decide or check: a question, an assumption, a doubt, a gap or a conflict. The rest of the draft text counts for one kind of act alone: the person changes a value that the draft states, such as a time, a number, a name or a place, and gives a reason for the change. A reason is a fact from a source or the brief, a comparison, or an effect on the people or the task. Give as ai_act the entry that wrote the value. A change to a value that decides an open choice goes to item 6. The part of a chat message that describes its own draft reports what it flags and nothing else.
- In the list: the AI reports that its route crosses a closed footbridge. The person replies "then go round by the pond".
- In the list: the AI offers a plain or a striped border for the flyer. The person picks the striped border.
- In no list: the AI asks "Shall I add a line on gloves?" The person replies "Sure, add it" or "No, leave it as it is." A bare yes or a bare no to an AI proposal adds no decision.
- In no list: the AI sums up the park map. The person replies "Keep all of that in mind." A general request to use everything the AI reported adds no decision.
- In no list: the AI reports the gate hours, and the person types those hours into the flyer in a saved edit. The edit copies what the AI reported.
- In no list: the AI reports that the tool list is short of gloves. The person replies "Use a friendlier tone." The act names nothing the AI reported.
- In the list: the AI's flyer draft states a 9 am start and flags nothing. The person replies "Make it 10 am; the park map says the gate opens at 9:30." It changes a value of the draft and gives a reason.
- In no list: the same draft, and the person replies "Make it 10 am." It gives no reason.
- In no list: a person message that reacts to an X entry. An X entry reports nothing.

- del_acts_on_findings (item 10), del_directs_on_draft (item 11): ai_act; person_act.

````

## Answer schema

````json
{
 "del_acts_on_findings": {
  "type": "array",
  "description": "Item 10: pairs in which the AI reports a fact, a problem or an option. A later person act names or answers that thing. The same act adds the person's own decision on that thing: a choice among what the AI found, a change, or a new direction. These go in no list: a bare yes or no to an AI proposal, and a general request to use everything the AI reported. A saved edit that copies what the AI reported goes in no list too. An AI draft reports a thing when the draft flags it. The rest of its text counts when the person changes a value it states and gives a reason; a change with no reason goes in no list. The part of a chat message that describes its own draft reports what it flags and nothing else. A pick among AI options for an open choice goes to del_choices.",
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
     "description": "The AI act that reports the finding. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    },
    "person_act": {
     "type": "string",
     "description": "The person act that names or answers the finding and adds the decision. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    }
   }
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | Acts on something the AI found |
| phrase | made a decision on something the AI found or wrote |

## Used by

- recovery_day
- acme_hr

## Locks
