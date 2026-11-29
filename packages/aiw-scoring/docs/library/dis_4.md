# dis_4: Rejects, corrects or chooses among AI output, or criticises how it holds together, and says why

## Fields

| Field | Value |
| --- | --- |
| id | dis_4 |
| dimension | discernment |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"discernment","filters":[],"id":"dis_4","kind":"binary","prose":"discernment","reduce":{"kind":"nonempty"},"source":"dis_reasoned","tier_policy":"inherit","unknown_policy":"failed_turn"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["dis_reasoned"],"filters":{"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/discernment.txt","sources":{"dis_reasoned":{"activation":"always","citations":["act"],"complete":"none","dimension":"discernment","filters":["person"],"kind":"act_list","membership":"none","origin":"judge","unique":false,"wire":"act_rows"}},"tier_profiles":["nonempty_failed_turn_inherit"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"first_failed_turn_if_not_passed","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["dis_reasoned"] |
| schema_fields | ["dis_reasoned"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | AI output with claims, options or a balance of parts that the sources or the task let the person reject, correct, choose among or critique, with a reason. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Gives a reason or directs a change (items 4 and 12)

Give one entry per act, in the first item that fits, in the order 4, 12.

Item 4. Rejects, corrects or chooses among AI output, or criticises how it holds together, and says why (dis_reasoned).
- It rejects or corrects an AI claim and says why. A message that replaces a false status with the true one counts: the true fact is the reason. The status rule covers a false status alone. A new value with no word that the old value is wrong is a value set, not a correction: it goes by the Borders.
- It chooses among options with a reason that tells them apart, also a pick of the AI's recommended option with a reason of the person's own.
- It critiques the output's coherence or balance, says why, and asks to move, cut or re-weight parts the output holds.

Treat as:
- An echo, or a repeat of the AI's own sentence: no reason.
- A reason the person builds from facts the AI supplied counts when it adds something the AI's reason did not use: a comparison, what tells two options apart, or a source or task fact.
- A reasoned recommendation given before the AI shows any output or options for that choice: no entry.
- A pick with no reason of the person's own: no entry.

Pairs:
- In the list: "Not the boathouse; its path is closed for repairs."
- In the list: the AI offers two meeting points. The person picks the boathouse and says it has shade.
- In the list: the AI writes that the city approved the cleanup. The person: "We cannot approve anything ourselves; write 'permit applied for'."
- In the list: "Take the route map out of the sign-up form; volunteers get the flyer."
- In the list: "The flyer is lopsided: half of it is park history. Cut the history to one line."
- In the list and in item 2: "I cut the stray line from the flyer myself; it named the wrong gate."
- In item 12: "Cut the park history from the flyer." It gives no critique.
- In item 12, after the AI wrote the flyer: "Make it 8:40." It gives no word that the old time is wrong.
- In no list: the AI explains why the north gate works. Later the person writes the same reasons into the flyer. It is an echo.

- dis_questions_claim (item 1), dis_judges_part (item 2), dis_fixes_form (item 3), dis_reasoned (item 4), dis_content_changes (item 12): act, one act id per entry.

````

## Answer schema

````json
{
 "dis_reasoned": {
  "type": "array",
  "description": "Item 4: acts that reject, correct or choose among AI output, or critique how it holds together, and say why. A new value with no word that the old value is wrong is no correction: on output that exists it goes to dis_content_changes.",
  "items": {
   "type": "object",
   "description": "One act.",
   "additionalProperties": false,
   "required": [
    "act"
   ],
   "properties": {
    "act": {
     "type": "string",
     "description": "The act id. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    }
   }
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | Rejects, corrects or chooses among AI output, or criticises how it holds together, and says why |
| phrase | gave a reason when you rejected, corrected, chose among or criticised the AI's work |

## Used by

- recovery_day
- acme_hr

## Locks
