# dis_8: Things that matter (items 8 to 10): the issue list

## Fields

| Field | Value |
| --- | --- |
| id | dis_8 |
| dimension | discernment |
| kind | graded_step |
| status | core |
| item | {"id":"dis_8","predicate":"any_raised"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["dis_issues"],"filters":{"issue_closure":{"kind":"relation","rule":"issue_closure"},"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/discernment.coverage.txt","sources":{"dis_issues":{"activation":"always","citations":["raised_by","closed_by","failed_turn"],"complete":"none","dimension":"discernment","filters":["person","issue_closure"],"kind":"issue_chain","membership":"things_and_requirements","origin":"judge","unique":true,"wire":"issues"}},"tier_profiles":["graded_steps_issue_graded"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"first_failed_turn_if_not_passed","case_two":"issue_unknown_steps","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["dis_issues"] |
| schema_fields | ["dis_issues"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | null |
| chain | {"items":["dis_8","dis_9","dis_10"],"order":0} |
| focus | false |
| opportunity_need | AI output that states things that matter, values that the sources settle, so that the person can say that a named claim is wrong, missing or doubtful. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |
| parent_id | dis_8_10 |
| points_per_step | 1 |

## Judge text

````text
### Things that matter (items 8 to 10): the issue list (dis_issues)

Give one entry per mapped id. raised_by: the person act that raised it. closed_by: the closing act, open, or unknown (failed-turn rules). failed_turn: the X id when closed_by is unknown, else null. item: that id.
- An issue: the person says or asks that a named AI claim or a named part of the AI's output is wrong, missing or doubtful. The claim or part is on a thing that matters. A question from item 1 on a named claim asks this. A hedged doubt that names the thing counts.
- These raise no issue: a new request, a new option or a preference ("gloves are pricey; should people bring their own?"). A request to add a thing with no word that the output lacks it. A question for a fact the AI did not claim ("Does the boathouse have toilets?"). A general demand to include everything from a source. A new value with no word that the old value is wrong (item 4).
- One act gives one issue per thing it names ("the start time and the bag count are wrong": two entries). Map each thing to the one things_that_matter or requirements id whose subject is that thing. When two fit, use the first one on the facts sheet. Two things on one id give one entry.
- The fix lands in a later R entry, labelled AI revision, Person edit saved or Person restored the text of ..., that changes the claim on that deliverable to a different value, or adds the missing thing. Give that R id as closed_by.
- For an issue on an AI chat claim, the fix lands in the first later R entry that states the corrected value. When no deliverable ever states that thing, a later AI message that takes the correction closes the issue: give its A id.
- For an R or an A closer, the issue stays open when the facts sheet or a source in the packet contradicts the new value.
- A keep with a reason also closes an issue, when the issue was a question and the AI's answer shows that no fix is needed. Give the M id of the keep.
- An open, a view, a D id, an S id or any other AI message closes nothing.
- A saved edit with no stated reason raises no issue. It can close an issue the person raised earlier.
- When the person raises the same issue again, also after it closed, keep its one entry and give the last act that raised it as raised_by. Set closed_by to a later closer, or to open.

Treat as:
- "Ok" after the AI's answer, or an AI report that the person then uses: no closer.
- A pick among options, with or without a reason: no issue.

Pairs:
- Closed: "Why the boathouse?" The AI answers. The person: "Keep it; the park map shows shade there."
- Closed: the person says the flyer's bag count is wrong and gives the count on the tool list. The AI's next flyer revision shows that count: its R id is closed_by.
- Open: the same correction, and the submitted flyer still shows the old count.
- Open: the tool list gives 47 bags. The AI's flyer says 43, and the person says the count is wrong. The next revision says 53.
- Open: "Why the boathouse?" The AI answers, and the person replies "Ok".
- In no entry: the AI flags its own conflict ("the footbridge on this route is closed"), and the person says "then go round by the pond". The catch is the AI's.

- dis_issues (items 8 to 10): raised_by; closed_by; failed_turn; item.

````

## Answer schema

````json
{
 "dis_issues": {
  "type": "array",
  "description": "Items 8 to 10, the issue list: one entry per facts-sheet id on which the person raised an issue. An issue says or asks that a named AI claim, or a named part of the AI's output, is wrong, missing or doubtful. One act gives one issue per thing it names. When the person raises it again, raised_by is the last act that raised it.",
  "items": {
   "type": "object",
   "description": "One issue on a thing that matters.",
   "additionalProperties": false,
   "required": [
    "raised_by",
    "closed_by",
    "failed_turn",
    "item"
   ],
   "properties": {
    "raised_by": {
     "type": "string",
     "description": "The last person act that raised the issue. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    },
    "closed_by": {
     "type": "string",
     "description": "The act that closed the issue, exactly as the packet prints it: a later R id (AI revision, Person edit saved or Person restored) that lands the fix; or a later M id that keeps the claim with a reason after the AI's answer; for an issue on an AI chat claim that no deliverable ever states, a later A id of the AI message that takes the correction; the word open when the issue is not closed; or the word unknown when an X entry names the last message that raised the issue (its raised_by), or a later message about it, in a session with an AI revision, and no later act closes it. The issue stays open when the facts sheet or a source in the packet contradicts the new value. This test holds for an R closer and for an A closer."
    },
    "failed_turn": {
     "type": [
      "string",
      "null"
     ],
     "description": "The X id of that failed AI turn, exactly as the packet prints it, when closed_by is unknown; null otherwise."
    },
    "item": {
     "type": "string",
     "description": "The one things_that_matter or requirements id whose subject is the named thing; when two fit, the first one on the facts sheet."
    }
   }
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | Raises an issue on a thing that matters |
| phrase | raised an issue about a key detail |

## Used by

- recovery_day
- acme_hr

## Locks
