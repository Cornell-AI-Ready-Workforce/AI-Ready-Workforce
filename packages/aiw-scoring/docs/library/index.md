# Rubric library

| Id | Name | Dimension | Kind | Status | Trigger | Tier |
| --- | --- | --- | --- | --- | --- | --- |
| des_1 | Does the person write any instruction of their own? | description | binary | core | null | {"guess":false,"tier":"easy"} |
| des_2 | States the goal or reader in the person's own words | description | binary | core | null | {"guess":false,"tier":"hard"} |
| des_3 | Adds content or a value the brief does not give | description | binary | core | null | {"guess":false,"tier":"medium"} |
| des_6 | Sets the form or style of a file | description | binary | core | null | {"guess":false,"tier":"medium"} |
| des_10 | Names a source and what to take from it | description | binary | core | null | {"guess":false,"tier":"hard"} |
| des_11 | Sets the steps or the order of the work | description | binary | core | null | {"guess":false,"tier":"hard"} |
| des_13 | Sets how the AI works with the person | description | binary | core | null | {"guess":false,"tier":"hard"} |
| des_16 | States a condition, limit or leave-out | description | binary | core | null | {"guess":false,"tier":"medium"} |
| des_20 | Names a specific requirement a file must hold | description | binary | core | null | {"guess":false,"tier":"medium"} |
| del_5 | Changes who does a step after the AI fails at it | delegation | binary | held | null | {"guess":false,"tier":"medium"} |
| del_6 | Open choices | delegation | binary | core | null | {"guess":false,"tier":"medium"} |
| del_9 | Open choices | delegation | binary | core | null | {"guess":false,"tier":"medium"} |
| del_10 | Acts on something the AI found | delegation | binary | core | null | {"guess":false,"tier":"hard"} |
| del_11 | Directs the next piece of work on an AI draft | delegation | binary | core | null | {"guess":false,"tier":"hard"} |
| dis_1 | Questions an AI claim: asks whether it is true or where it comes from | discernment | binary | core | null | {"guess":false,"tier":"hard"} |
| dis_2 | Judges a named part of the AI's output: says whether it fits the task | discernment | binary | core | null | {"guess":false,"tier":"medium"} |
| dis_3 | Asks to fix the form, length, tone or style of the AI's output | discernment | binary | core | null | {"guess":false,"tier":"medium"} |
| dis_4 | Rejects, corrects or chooses among AI output, or criticises how it holds together, and says why | discernment | binary | core | null | {"guess":false,"tier":"medium"} |
| dis_12 | Directs a change to the content of the AI's output | discernment | binary | core | null | {"guess":false,"tier":"medium"} |
| dis_8 | Things that matter (items 8 to 10): the issue list | discernment | graded_step | core | null | {"guess":false,"tier":"medium"} |
| dis_9 | Things that matter (items 8 to 10): the issue list | discernment | graded_step | core | null | {"guess":false,"tier":"hard"} |
| dis_10 | Things that matter (items 8 to 10): the issue list | discernment | graded_step | core | null | {"guess":false,"tier":"hard"} |
| dil_1 | Names a check on a thing that matters | diligence | binary | core | null | {"guess":false,"tier":"medium"} |
| dil_2 | Asks for a general check after the work exists | diligence | binary | core | null | {"guess":false,"tier":"medium"} |
| dil_4 | Removes content that must not be shared | diligence | binary | core | {"facts_field":"must_not_share","when":"nonempty"} | {"guess":true,"tier":"hard"} |
| dil_6 | Opens the final version of at least one AI-changed file | diligence | binary | core | null | {"guess":false,"tier":"easy"} |
| dil_7 | Opens the final version of every AI-changed file | diligence | binary | core | null | {"guess":false,"tier":"easy"} |
| dil_8 | Hand-edits a file after the AI's last change, and the edit improves it | diligence | binary | core | null | {"guess":false,"tier":"medium"} |
| dis_13 | Record only: the unreasoned-edits list | discernment | binary | core | null | {"guess":false,"tier":"hard"} |
| dil_9 | Names a check on a thing that matters | diligence | binary | core | null | {"guess":false,"tier":"hard"} |
| des_15 | des_15 | description | gate | core | null | null |
| des_18 | des_18 | description | gate | core | null | null |
| del_12 | Hands an open choice to the AI with no basis | delegation | gate | core | null | null |
| dil_5 | dil_5 | diligence | gate | core | {"facts_field":"must_not_share","when":"nonempty"} | null |
| des_21 | des_21 | description | gate | core | null | null |
| dil_10 | dil_10 | diligence | code_fault | core | {"facts_field":"must_not_share","when":"nonempty"} | null |
