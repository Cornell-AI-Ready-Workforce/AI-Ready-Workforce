# des_2: States the goal, the reader or what matters most, in the person's own words

## Fields

| Field | Value |
| --- | --- |
| id | des_2 |
| dimension | description |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"description","filters":[],"id":"des_2","kind":"binary","prose":"description","reduce":{"kind":"nonempty"},"source":"des_goal","tier_policy":"pending_then_majority","unknown_policy":"standard"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["des_goal"],"filters":{"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/library/snapshots/s4.json","sources":{"des_goal":{"activation":"always","citations":["self"],"complete":"none","dimension":"description","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_ids"}},"tier_profiles":[],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["des_goal"] |
| schema_fields | ["des_goal"] |
| trigger | null |
| tier | {"guess":false,"tier":"hard"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | A deliverable with a purpose, a reader or a priority that the person can state to the AI in their own words at any time. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Item 2. States the goal, the reader or what matters most, in the person's own words (des_goal)

List each act that says, in the person's own words, what a file is for, who will read it, or what matters most in the work.
- In the list: "The flyer has to get families with young children to sign up."
- In this list and in item 6: "Most readers are new to the park, so keep it plain." Two acts.
- In the list, at any time: "The most important thing is that new volunteers feel welcome." It names what matters most.
- In item 1 alone: the person pastes the brief's line on the goal.
- In item 1 alone: "The most important thing is that the flyer is good." It names nothing that matters more than the rest.
- In Delegation item 9 alone: "What matters most for the meeting point is shade." It is a criterion for an open choice.

- des_specific_requirements (item 20), des_new_content (item 3), des_form (item 6), des_sources (item 10), des_condition (item 16), des_steps (item 11), des_ask_first (item 13), des_goal (item 2): each a list of act ids.

````

## Answer schema

````json
{
 "des_goal": {
  "type": "array",
  "description": "Item 2: acts that say, in the person's own words, what a file is for, who will read it, or what matters most in the work. A pasted line of the brief goes to des_writes alone. What matters most for an open choice goes to Delegation item 9. An act counts at any time, before and after the AI writes the file. Empty when no act does this.",
  "items": {
   "type": "string",
   "description": "An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | States the goal, the reader or what matters most, in the person's own words |
| phrase | said in your own words what a file was for, who would read it or what mattered most |

## Used by

- recovery_day
- acme_hr

## Locks
