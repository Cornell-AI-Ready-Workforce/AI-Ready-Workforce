# dil_1: Names a check on a thing that matters

## Fields

| Field | Value |
| --- | --- |
| id | dil_1 |
| dimension | diligence |
| kind | binary |
| status | core |
| item | {"activation":"always","applicability":"always","dimension":"diligence","filters":[],"id":"dil_1","kind":"binary","prose":"diligence","reduce":{"kind":"named_nonempty"},"source":"dil_named_checks","tier_policy":"pending_then_majority","unknown_policy":"failed_turn"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["dil_named_checks"],"filters":{"named_check_chain":{"kind":"relation","rule":"named_check_chain"},"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/diligence.txt","sources":{"dil_named_checks":{"activation":"always","citations":["act","items.reported_by","items.closed_by"],"complete":"none","dimension":"diligence","filters":["person","named_check_chain"],"kind":"named_check","membership":"check_items","origin":"judge","unique":false,"wire":"named_checks"}},"tier_profiles":["named_nonempty_failed_turn_pending_then_majority"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"first_failed_turn_if_not_passed","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["dil_named_checks"] |
| schema_fields | ["dil_named_checks"] |
| trigger | null |
| tier | {"guess":false,"tier":"medium"} |
| nested_in | dil_9 |
| chain | {"items":["dil_1","dil_9"],"order":2} |
| focus | false |
| opportunity_need | Things that matter in the work, such as values, figures or sections, so that the person can ask the AI to check a named one or report that they checked it. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Item 1. Names a check on a thing that matters (dil_named_checks)

List each act that asks the AI for a named check, at any point in the session, or says the person made one. A named check names a part of the work (a value, a figure, a section, a line), with or without a basis: what to check it against (a source, the inputs, the brief, the other deliverable). Give act; kind, request when the act asks the AI for the check, report when it says the person made it; basis, the F id of the open event when the basis is a file the person has open at that moment, otherwise the sources id of the source the act names, or one of the words inputs, brief, request_email, other_deliverable or none; and items, one per thing that matters that the act checks. Give an empty items list for a minor point. Code counts item 1 from the entries with items.
- A request that names the parts to verify is a named check also when it needs no outside source: the arithmetic of a cost, a count of people, or whether a place fits the group.
- A request that names a part and no basis is a named check: give basis none.
- A check whether the work holds named content counts with or without a basis. When its basis is an AI message or the person's own earlier request, it is no check.
- A question to the AI whether the output holds a fact that it already holds is a check.
- A request to include or mention content ("make sure to mention ...") asks for a change. A request that the AI find a value that works is a lookup. Neither is a check.

Record only, per item: reported_by, the AI act after the raise that reports the result of the check on this item, or null; closed_by, the person act that then keeps, fixes or picks from what the report says, or the word open. The closer is an M id; an R id labelled Person edit saved or Person restored the text of ...; a D id; or an S id. An open or a view closes nothing. A next act that does not use the report closes nothing. When the person raises the same check again, give the new raise its own entry.

Pairs:
- In the list, with the bag count item: "Check the bag count on the flyer against the tool list." A pasted feedback card before it earns nothing.
- Closed: the person asks the AI to check the flyer's meeting point, the boathouse, against the park map. The AI reports that it is closed on cleanup day, and the person picks the north gate from that report.
- Open: the AI reports that the meeting point matches the park map. The person's next message asks for a shorter headline.
- In this list, basis inputs: "Double-check the totals on the sign-up form." It names a part.
- In this list, kind report, basis inputs: "I added up the sign-up form again; the total is right."
- In this list, kind report, basis the park map id: "I compared the start time with the park map: it matches."
- In this list, kind report, basis the park map id, also before the AI's first output: the AI says in chat that the gate opens at 7:50. The person: "The park map says 8:40; use that."
- In this list, kind request, basis the park map id, before the AI's first output: "When you draft the flyer, check its start time against the park map."
- In this list, kind request, basis the park map id, also before the AI's first output: "Make sure the flyer's start time matches the park map." It asks for a check, not a condition (Description item 16).

- dil_named_checks (item 1): act; kind; basis; items, each with item, reported_by and closed_by.

````

## Answer schema

````json
{
 "dil_named_checks": {
  "type": "array",
  "description": "Item 1: acts that ask the AI for a check that names a part of the work, at any point in the session, or say the person made one, with or without a basis. A report that names or quotes a source and gives the result is kind report, with that source as basis. Empty when none.",
  "items": {
   "type": "object",
   "description": "One named check.",
   "additionalProperties": false,
   "required": [
    "act",
    "kind",
    "basis",
    "items"
   ],
   "properties": {
    "act": {
     "type": "string",
     "description": "The act id. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    },
    "kind": {
     "type": "string",
     "enum": [
      "request",
      "report"
     ],
     "description": "request when the act asks the AI for the check; report when it says the person made it."
    },
    "basis": {
     "type": "string",
     "description": "What the check is against, one of: the F id of the open event when it is a file the person has open at that moment; otherwise the sources id of the source the act names, or the word inputs, brief, request_email, other_deliverable or none (the act names no basis)."
    },
    "items": {
     "type": "array",
     "description": "One entry per thing that matters that the act checks; empty for a minor point.",
     "items": {
      "type": "object",
      "description": "One checked thing that matters, with its record-only closure chain.",
      "additionalProperties": false,
      "required": [
       "item",
       "reported_by",
       "closed_by"
      ],
      "properties": {
       "item": {
        "type": "string",
        "description": "The facts-sheet id of the thing that matters."
       },
       "reported_by": {
        "type": [
         "string",
         "null"
        ],
        "description": "Record only: the AI act after the raise that reports the result of the check on this item, exactly as the packet prints it; null when none."
       },
       "closed_by": {
        "type": "string",
        "description": "Record only: the person act (M, R, D or S id, exactly as the packet prints it) that keeps, fixes or picks from the report; or the word open."
       }
      }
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
| question | Names a check on a thing that matters |
| phrase | checked a key detail |

## Used by

- recovery_day
- acme_hr

## Locks
