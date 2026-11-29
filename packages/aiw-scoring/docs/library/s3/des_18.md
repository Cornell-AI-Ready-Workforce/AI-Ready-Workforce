# des_18: des_18

## Fields

| Field | Value |
| --- | --- |
| id | des_18 |
| dimension | description |
| kind | gate |
| status | core |
| item | {"applicability":"material_gaps","dimension":"description","effect":{"kind":"information"},"id":"des_18","predicate":"nonempty","prose":"description","source":"des_material_gaps","unknown_policy":"final_fault"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["des_material_gaps"],"filters":{"ai_or_revision":{"allow":["A","R"],"kind":"citation_prefix","nonempty":true}},"question_source":null,"sources":{"des_material_gaps":{"activation":"always","citations":["acts"],"complete":"none","dimension":"description","filters":["ai_or_revision"],"kind":"fact_rows","membership":"material_gaps","origin":"judge","unique":true,"wire":"faults"}},"tier_profiles":[],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"none","missing_final":"when_no","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["des_material_gaps"] |
| schema_fields | ["des_material_gaps"] |
| trigger | null |
| tier | null |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | Gate, not rated and kept in every unit: it reads the material gaps on the facts sheet, so it can record a gap only when the facts sheet lists a choice that the work needs and no source settles. |
| passes | [{"lock":"L526","scenario":"recovery_day","unit_label":"recovery_day_v1"},{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
### Faults

Item 18. Leaves a choice the work needs unstated (des_material_gaps): give an entry for each id under material_gaps that is a gap, at most one per id, with the act ids behind it.
- The item is a gap when the final work needs it and neither a person direction, a value the person saves, nor a source settles it, so the AI chose it or the final work leaves it out.
- Give as acts the R id of the final revision that shows the AI's choice or the gap, or the A id of the AI act that chose it.
- A value the AI took from a source: settled by that source, also when the person said nothing about it.
- An open choice that is not under material_gaps and that the AI decides: no material gap. An id under material_gaps is a gap also when its subject is an open choice, until a person message or saved edit decides it, or hands it to the AI with a basis.
- In the gap list: the person says nothing about rain, no source settles it, and the AI writes a rain plan into the flyer.
- With route and route_reason also under material_gaps: the person names no route, and the AI writes one into the flyer: route is a gap. The person writes "Take the river path", and the AI writes "The river path is shaded" into the flyer: route is settled, route_reason is a gap. "Pick the route with the most shade, from the park map": no gap for either id.

- des_material_gaps (item 18): id, the material_gaps id; acts.

````

## Answer schema

````json
{
 "des_material_gaps": {
  "type": "array",
  "description": "Item 18, fault: an entry for each material_gaps id that is a gap, at most one per id: the final work needs it, and neither a person direction, a value the person saves, nor a source settles it. Empty when no id is a gap.",
  "items": {
   "type": "object",
   "description": "One material gap.",
   "additionalProperties": false,
   "required": [
    "id",
    "acts"
   ],
   "properties": {
    "id": {
     "type": "string",
     "description": "The material_gaps id from the facts sheet."
    },
    "acts": {
     "type": "array",
     "description": "At least one id: the R id of the final revision that shows the gap or the AI's choice, or the A id of the AI act that chose it.",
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
| question | null |
| phrase | null |

## Used by

- recovery_day
- acme_hr

## Locks
