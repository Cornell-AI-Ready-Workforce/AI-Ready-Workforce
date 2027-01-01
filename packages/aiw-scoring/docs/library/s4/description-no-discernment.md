# Description without Discernment

All draft 16 units use the same Description schema.

## Replacement section

````text
Fixes and new directions, on AI output or an AI chat claim, at any point:
- File timing: this session has no Discernment rating, so a direction counts at any time, before and after the AI writes a file. Judge an act on output that exists by what it asks for, with the same items as an act on work the AI has not written.
- A request to change the form, length, tone or style of output goes to item 6. A bare wish such as "make it better" goes in item 1 alone.
- A value, fact, section or detail that the person asks the AI to add, correct or state goes to item 20, with or without a reason, and also to item 3 when the brief does not give it.
- A request in a message to cut content or keep it out goes to item 16, unless it is content that must not be shared. A request in a message to move a named part goes to item 6.
- A direction counts also when the output already shows what it asks for.
- A direction on how the AI works with the person or replies goes to item 13, also when it judges the AI's earlier turns.
- A verdict on the work that asks for nothing, with or without a reason, goes in no list.
- Where a line or a pair names a Discernment item, fill the Description lists and leave the Discernment part out.
- A value that decides an open choice goes to Delegation item 6.


````

## Schema descriptions

- `des_specific_requirements` Item 20: acts that name a value, a fact, a section, an item or a detail that a file must state or hold, restated from the brief or new. A form or style target goes to des_form alone; a rule, a match or a leave-out goes to des_condition alone. A value that decides an open choice goes to Delegation. An act counts at any time, before and after the AI writes the file. Empty when no act does this.
- `des_new_content` Item 3: the acts of des_specific_requirements whose content or value neither the brief nor the request email gives. An act counts at any time, before and after the AI writes the file. Empty when no act does this.
- `des_form` Item 6: acts that set the layout, structure, order of content, length, tone or style of a file, restated or new. A target for the AI's own replies goes to des_ask_first. An act counts at any time, before and after the AI writes the file. Empty when no act does this.
- `des_sources` Item 10: acts that name a source and the thing to take from it, or say which source to trust for a named thing. A bare pointer to the files or the sources goes to des_writes alone. A source that is the basis for an open choice handed to the AI goes to Delegation item 9. An act counts at any time, before and after the AI writes the file. Empty when no act does this.
- `des_condition` Item 16: acts that state a rule the content must follow, a match between the deliverables, or a thing the work must leave out or avoid, and name the thing to test: a value, a figure, a section or a line, the content a leave-out keeps out, or the source, rule or other deliverable the work must meet. A specific rule restated from the brief, the request email or a source counts. A demand that names nothing to test goes to des_writes alone. A check request goes to Diligence. A criterion for picking an open choice goes to Delegation item 9. An act counts at any time, before and after the AI writes the file. Empty when no act does this.
- `des_steps` Item 11: acts that set the steps of the work or the order of its parts, also one part now and another later. A request for the AI's plan goes to des_writes alone. An act counts at any time, before and after the AI writes the file. Empty when no act does this.
- `des_ask_first` Item 13: acts that tell the AI to ask first, list its assumptions, flag doubt or push back, or set the style of its replies, also when the act judges the AI's earlier turns. An act counts at any time, before and after the AI writes the file. Empty when no act does this.
- `des_goal` Item 2: acts that say, in the person's own words, what a file is for, who will read it, or what matters most in the work. A pasted line of the brief goes to des_writes alone. What matters most for an open choice goes to Delegation item 9. An act counts at any time, before and after the AI writes the file. Empty when no act does this.
