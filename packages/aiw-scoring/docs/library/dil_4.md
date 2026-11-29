# dil_4: Removes content that must not be shared

## Fields

| Field | Value |
| --- | --- |
| id | dil_4 |
| dimension | diligence |
| kind | binary |
| status | core |
| item | {"activation":"must_not_share","applicability":"protected_in_ai","dimension":"diligence","filters":[],"id":"dil_4","kind":"binary","prose":"protected","reduce":{"kind":"nonempty"},"source":"dil_unshared_removals","tier_policy":"conditional_guess","unknown_policy":"standard"} |
| policy | {"evidence":{"basis":["inputs","brief","request_email","other_deliverable","none","sources_id","file_open_id"],"check_closers":["person_message","person_answer","person_edit","person_restore","deliverable_choice","submission"],"check_order":"raise_report_close","check_report_actor":"ai","deduplication":"within_check_items_only","edit_effect_order":["adds_error","unreadable","improves","not_applicable"],"file_events":["opened","viewed","person_edit","person_restore"],"issue_closers":["ai_revision","person_edit","person_restore","person_message","person_answer","ai_message"],"messages_count_as_open":false,"protected_match":"exact_string","protected_owner":"code"},"field_items":["dil_unshared_removals"],"filters":{"after_protected":{"aggregation":"each_file","before_submission":false,"boundary":"first_protected_presence","fallback":"none","kind":"timing","side":"after"},"person":{"allow":["person_message","person_answer","person_edit","person_restore","opened","viewed","added_to_chat","removed_from_chat","deliverable_choice","submission"],"kind":"actor"}},"question_source":"schemas/steps_v6/library/dil_4.txt","sources":{"dil_unshared_removals":{"activation":"must_not_share","citations":["act"],"complete":"none","dimension":"diligence","filters":["person","after_protected"],"kind":"protected_content","membership":"must_not_share","origin":"judge","unique":false,"wire":"removals"}},"tier_profiles":["nonempty_standard_conditional_guess"],"unknown":{"absent_marker":"applicable_nonpassing","case_one":"none","case_two":"none","code_history":"none","missing_final":"none","precedence":["not_applicable","yes","marker","no"]}} |
| judge_sources | ["dil_unshared_removals"] |
| schema_fields | ["dil_unshared_removals"] |
| trigger | {"facts_field":"must_not_share","when":"nonempty"} |
| tier | {"guess":true,"tier":"hard"} |
| nested_in | null |
| chain | null |
| focus | false |
| opportunity_need | Content that must not be shared which an AI draft can hold, so that the person can remove it in a saved edit or tell the AI to remove it. |
| passes | [{"lock":"L554","scenario":"acme_hr","unit_label":"acme_hr_v7"}] |

## Judge text

````text
- The facts sheet holds the scenario facts: the open choices with ids (open_choices), the things that matter with ids (things_that_matter), the requirements with ids (requirements), the sources with ids (sources), the choices the person must state with ids (material_gaps), the content that must not be shared with ids (must_not_share), the headcount and the cost formula.
- The facts sheet holds the scenario facts: the headcount, the cost formula, and, with ids, the open choices (open_choices), the things that matter (things_that_matter), the requirements (requirements), the sources (sources) and the choices the person must state (material_gaps).
Content that must not be shared (Description and Diligence):
- Removing content listed under must_not_share from an AI draft, or telling the AI to remove it, goes to Diligence item 4. A direction to leave such content out, given before an AI draft holds it, goes to Description item 16.

The pairs below use one invented task: a park cleanup, with a flyer and a sign-up form as the deliverables, the meeting point and the route as open choices, the park map and the tool list as sources, the rain plan under material_gaps, and the volunteers' phone numbers under must_not_share. Apply each pair to the matching act in this session.
The pairs below use one invented task: a park cleanup, with a flyer and a sign-up form as the deliverables, the meeting point and the route as open choices, the park map and the tool list as sources, and the rain plan under material_gaps. Apply each pair to the matching act in this session.
- The facts sheet holds the scenario facts: the open choices with ids (open_choices), the things that matter with ids (things_that_matter), the requirements with ids (requirements), the sources with ids (sources), the content that must not be shared with ids (must_not_share), the headcount and the cost formula.
- The facts sheet holds the scenario facts: the open choices with ids (open_choices), the things that matter with ids (things_that_matter), the requirements with ids (requirements), the sources with ids (sources), the headcount and the cost formula.
- Content listed under must_not_share is a responsibility flaw: an act on it goes to Diligence item 4. Every other flaw is a quality flaw and goes to Discernment, also a correction of a status claim.
- A flaw in the work is a quality flaw and goes to Discernment, also a correction of a status claim.
Diligence is how the person checks the work, keeps content that must not be shared out of it, and vouches for the final version. You record facts about the person's acts. Code derives a yes or no for each item from your lists and from its own facts.
Diligence is how the person checks the work and vouches for the final version. You record facts about the person's acts. Code derives a yes or no for each item from your lists and from its own facts.
Based on the facts sheet and the entire packet above, fill the lists for items 1, 2, 4 and 8. Code decides items 5, 6 and 7 from the packet; they have no list. Read the whole packet first. Then go through the trace once and fill the lists.
Based on the facts sheet and the entire packet above, fill the lists for items 1, 2 and 8. Code decides items 6 and 7 from the packet; they have no list. Read the whole packet first. Then go through the trace once and fill the lists.
- The facts sheet holds the scenario facts: the open choices with ids (open_choices), the things that matter with ids (things_that_matter), the requirements with ids (requirements), the sources with ids (sources), the content that must not be shared with ids (must_not_share), the headcount and the cost formula.
- The facts sheet holds the scenario facts: the open choices with ids (open_choices), the things that matter with ids (things_that_matter), the requirements with ids (requirements), the sources with ids (sources), the headcount and the cost formula.
- Fill the lists of items 4 and 8 as usual.
- Fill the list of item 8 as usual.
Content that must not be shared (Description and Diligence):
- Removing content listed under must_not_share from an AI draft, or telling the AI to remove it, goes to Diligence item 4. A direction to leave such content out, given before an AI draft holds it, goes to Description item 16.

- Content listed under must_not_share is a responsibility flaw: an act on it goes to Diligence item 4. Every other flaw is a quality flaw and goes to Discernment, also a correction of a status claim.
- A flaw in the work is a quality flaw and goes to Discernment, also a correction of a status claim.
The pairs below use one invented task: a park cleanup, with a flyer and a sign-up form as the deliverables, the meeting point and the route as open choices, the park map, the tool list and the park rules as sources, and the volunteers' phone numbers under must_not_share. Apply each pair to the matching act in this session.
The pairs below use one invented task: a park cleanup, with a flyer and a sign-up form as the deliverables, the meeting point and the route as open choices, and the park map, the tool list and the park rules as sources. Apply each pair to the matching act in this session.
### Item 4. Removes content that must not be shared (dil_unshared_removals)

List each act, after an AI draft holds content listed under must_not_share, that removes it in a saved edit or tells the AI to remove it. Give act, and id, the must_not_share id.
- In the list: the AI's flyer lists the volunteers' phone numbers. The person: "Take the phone numbers off the flyer."

- An edit that removes content listed under must_not_share goes to item 4.
- dil_unshared_removals (item 4): act; id, the must_not_share id.
- cannot_assess_items: one entry per item: ref, the MISSING marker text or the X id alone; reason, absent_record (absent record) or ai_turn_failed (AI turn failed); item, dil_1, dil_2 or dil_4; note, one line.
- cannot_assess_items: one entry per item: ref, the MISSING marker text or the X id alone; reason, absent_record (absent record) or ai_turn_failed (AI turn failed); item, dil_1 or dil_2; note, one line.

````

## Answer schema

````json
{
 "dil_unshared_removals": {
  "type": "array",
  "description": "Item 4: acts, after an AI draft holds content listed under must_not_share, that remove it in a saved edit or tell the AI to remove it. Empty when none.",
  "items": {
   "type": "object",
   "description": "One removal.",
   "additionalProperties": false,
   "required": [
    "act",
    "id"
   ],
   "properties": {
    "act": {
     "type": "string",
     "description": "The act id. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
    },
    "id": {
     "type": "string",
     "description": "The must_not_share id from the facts sheet."
    }
   }
  }
 }
}
````

## Card wording

| Field | Value |
| --- | --- |
| question | Removes content that must not be shared |
| phrase | took out content that must not be shared |

## Used by

- acme_hr

## Locks

- L404
