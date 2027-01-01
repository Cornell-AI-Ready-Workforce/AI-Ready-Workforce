````text
- It chooses among AI options with a reason that tells them apart, also a pick of the AI's recommended option with a reason of the person's own.

In field 4, a reason says why the output should change or why one option is better. It can be a fact from the brief, the request email, a source or the other deliverable, a comparison of options, or a consequence for the people or the task. It can also be a problem that the person names in the output: it repeats something, it is too long or over a limit, it is off topic, it is unclear, its tone is wrong for the reader, or it gives one point too much room. A bare verdict ("wrong", "not good", "I don't like it") names no problem and is no reason. A request for a tone, style or layout that names no problem ("make it friendlier", "as a table") is no reason in field 4.

Treat as:
- A message that asks to cut, shorten or change written output and names the problem counts in any words, with or without "because" or "since". It counts also when it does not say which other part gives the content, or which limit the length passes.
- A request for a shorter text that does not say the text is too long names no problem: "Make the flyer shorter", "Cut it to two lines".
- An echo, or a repeat of the AI's own sentence: no reason.
- A reason the person builds from facts the AI supplied counts when it adds something the AI's reason did not use: a comparison, what tells two options apart, or a source or task fact.
- A reasoned recommendation given before the AI shows any output or options for that choice: false.
- A rejection, correction or pick with no reason of the person's own: false.
- A rejection or correction in tentative words counts when it gives the reason: "Maybe not the boathouse; its path is closed for repairs."

Pairs. Each pair names every field that is true:
- Field 4: the AI proposes the boathouse in chat. The person: "Not the boathouse; its path is closed for repairs."
- Field 4: the AI offers two meeting points. The person picks the boathouse and says it has shade.
- Fields 4 and 12: the AI writes in the flyer that the city approved the cleanup. The person: "We cannot approve anything ourselves; write 'permit applied for'."
- Fields 4 and 12: "Take the route map out of the sign-up form; volunteers get the flyer."
- Fields 2, 4 and 12: "The flyer is lopsided: half of it is park history. Cut the history to one line." The problem is the room that the history takes.
- Fields 2, 4 and 12: "Cut the second paragraph of the flyer; it is off topic."
- Fields 2, 4 and 12: "The last line of the flyer just repeats the list of what to bring. Drop it." It names the part that already gives the content.
- Fields 4 and 12: "Take the gate hours out of the flyer's opening, since the timetable already shows them."
- Fields 2, 4 and 12: "The last line of the flyer is repetitive. Drop it." The problem is the repetition, and no other part needs a name.
- Fields 2, 3 and 4: "The sign-up form is too long for one page. Get it down to half." The problem is the length.
- Field 3 alone: "Make the sign-up form shorter." It names no problem.
- Fields 2, 3 and 4: "The flyer sounds too formal. Make it friendlier." The problem is the tone.
- Field 3 alone: "Make the flyer friendlier." It names no problem.
- Fields 2 and 12: "The second paragraph of the flyer is wrong. Change it." It gives a verdict and does not say what is wrong.
- Fields 2 and 4: "The bag count on the flyer is wrong; the tool list says 47." It asks for no change in words.
- Fields 2, 4 and 12: "The bag count on the flyer is wrong. Change it to 47; that is the number on the tool list."
- Field 4: the AI says in chat that the cleanup needs 60 bags. The person: "The tool list says 47 bags."
- Fields 4 and 12, after the AI wrote the flyer: "Make it 8:40; the gate is still locked at 8:00."
- Fields 4 and 12: the tool order on the sign-up form costs more than the limit in the request email. The person: "We cannot go over the 200 limit. Fix it." The limit is the reason.
- Field 2 alone: "I cut the stray line from the flyer myself; it named the wrong gate." It states a judgement and adds no fact.
- Field 12 alone: "Cut the park history from the flyer." It gives no reason.
- Field 12 alone, after the AI wrote the flyer: "Make it 8:40." It gives no reason.
- No field: the AI explains why the north gate works. Later the person writes the same reasons into the flyer. It is an echo.

### Field 12 (item 12). Directs a change to the content of written output (dis_content_changes)

True when the message asks the AI to add, cut or change content, a value, a source, a step or a condition in written output, with or without a reason. A request for content that the output leaves out counts, also when the brief, the request email, a source or an earlier direction asks for it. A request to bring information from a named source, the brief or the request email into written output counts, also when it names topics and no values. Field 12 reads the request: it is true also when the output already holds some or all of what the message asks for. A request that treats the information as already in that deliverable, and only asks to show it in another way, in another place or again, is a form change: field 3 is true and field 12 is false. A statement that the output lacks a named thing asks for the change, also "I do not see the start time on the flyer". A statement that a named value is wrong asks for no change by itself: field 2 is true, and field 12 is true only when the message also asks for the change in words. A polite request ("Can you add the gloves?") asks for the change. A proposal put as a question or a thought ("Should we drop the park history?" "I wonder if we need the route map.") asks for no change yet: field 12 is false. A message that only accepts the AI's offer is false.
- True, after the AI wrote the flyer: "Add a short note on gloves to the flyer." "Take the flyer's gate hours from the park map." "The flyer has no start time." "I do not see the gate hours on the flyer." "Use the park rules for the flyer's list of what to bring." "Make it 8:40." "The bag count on the flyer is wrong; fix it."
- False: "The bag count on the flyer is wrong." It asks for no change in words. Field 2 is true.
- True: "Add the bus stop to the flyer", also when the flyer already shows it. Field 12 reads the request.
- False: "Give the meeting point at the top of the flyer too." It treats the meeting point as already on the flyer. Field 3 is true.
- False: the AI offers to add a line on gloves to the flyer, and the person says "add that to the flyer". The content is the AI's offer.
- False: "Check the start time against the park map." It asks for no change. Field 1 is true.
- False: "The flyer's gate hours are right." It asks for no change.

### The things on which a message raises an issue (dis_things; items 8 to 10)

Code counts one issue for each id, across all rows. Code reads from the final-state list whether the issue is closed. Give an id in every row that raises an issue on it.

Give the things_that_matter and requirements ids on which this row raises an issue, each id once. A row raises an issue on a thing when one of its acts:
- questions or doubts an AI claim on that thing;
- says that an AI claim on that thing, or the part of written output that holds it, is wrong;
- gives a new value for an AI claim on that thing, with or without a word that the old value is wrong;
- says that written output lacks that thing.

The AI claim can stand in a deliverable or in chat. Give an id only in a row where field 1, 2, 4 or 12 is true. An act on a chat claim that fits none of these fields (an instruction to use a new value, with no question, no reason and no fact stated, before the AI wrote a deliverable) gives no id.

- One act can name several things ("the start time and the bag count are wrong": two ids). Map each thing to the one id whose subject is that thing. When two ids fit, use the first one on the facts sheet.
- Give no id for: a judgement that a claim or a part is right; a judgement of cost, length or balance that names no wrong claim; a request to cut content; a request to add a thing with no word that the output lacks it; a new request, option or preference on a thing the AI has not stated ("gloves are pricey; should people bring their own?"); a question for a fact the AI did not claim; a general demand to include everything from a source; a pick among AI options; the AI's catch; an accepted AI offer; a point with no id.

Pairs:
- The start-time id: after the AI wrote the flyer with a start time, "Make it 8:40."
- The bag-count id: "The bag count on the flyer is wrong; the tool list says 47."
- The gate-hours id: "I am not sure the gate opens that early."
- The start-time id: "The flyer has no start time."
- No id: "The flyer's gate hours are right."
- No id: "Add the gate hours to the flyer." It gives no word that the flyer lacks them.
- No id: "Why the boathouse?" In this task the meeting point has no thing id.
- No id: the AI flags its own conflict ("the footbridge on this route is closed"), and the person says "then go round by the pond". The catch is the AI's.

### A hand edit of AI work (dis_hand_edit; item 13)

Answer dis_hand_edit in the row of a saved edit. It is false in the row of a message and in the row of a restore.

True when the person adds, changes or removes content by hand in a deliverable that holds AI text. Content is what the text says: a fact, a value, a reason, a step, a sentence, a line. The edit needs no facts-sheet line: the facts sheet does not list everything that a sound edit can touch. A cut of content that the person does not need counts, also when that content is not wrong. An added sentence counts, a changed value counts, and so does a sentence that the person writes again in other words. A message that explains the edit changes nothing here. Read the added and the removed text of the row, and decide what the edit does. Do not rate whether it is the best edit.

The field is false for these edits:
- An edit in a deliverable that holds no AI text. The row's line in the candidates block names the deliverables that hold an AI revision before the edit. When that line does not name the deliverable that the edit changes, the person wrote there alone, and the edit is no reaction to AI work.
- An edit that changes no content. Only these change no content: the person's name or a signature in place of a placeholder; a greeting, a thanks or a closing line; a fix of spelling, grammar, punctuation or capital letters; spacing, line breaks, heading marks and other layout; a save with no change of words. An edit that holds one of these and also a change of content is true.
- A restore. It puts back an earlier version in one step, and the person writes nothing in it.

- True: the AI wrote the flyer. The person cuts the park history paragraph from the flyer in a saved edit.
- True: the person types "We start at 8:40 because the gate is locked until 8:30." into the AI's flyer in a saved edit.
- True: the person changes the bag count on the AI's flyer from 43 to 47 in a saved edit.
- True: the person writes the AI's first paragraph again in plainer words in a saved edit.
- False: the person puts their name in place of "[Your name]", adds "Thank you all!" and corrects a spelling mistake.
- False: the AI wrote only the flyer. The person types the sign-up form by hand in a saved edit. The row's line does not name the sign-up form.
- False: the person restores the flyer to the version that the AI wrote before.

### The things a saved edit changes (dis_unreasoned_edits)

This list is separate from dis_hand_edit. It names the facts-sheet lines that an edit touches, and it can be empty when dis_hand_edit is true.

In the row of a saved edit that sets, changes or removes the value of a thing that matters, give the facts-sheet id of each such thing, also when the AI did not write the text that the edit changes. A saved edit is text that the person typed, changed or removed by hand. The row of a restore gives no id: a restore puts back an earlier version of a deliverable in one step, the starting template or text that the AI or the person wrote before, and the person writes nothing in it. An edit that the person makes by hand after a restore is a saved edit. Leave an id out when a person message anywhere in the trace explains that change. Any explanation counts here, also a judgement of the old text; the field 4 test does not apply. One edit can set several things: give the id of each facts-sheet line whose value or condition the edited text sets, changes or removes, also a line that asks that deliverable to give the value. Leave dis_unreasoned_edits empty in the row of a restore and in every other row.
- No id: the person writes "The bag count is wrong; the tool list says 47", and later changes the count to 47 in a saved edit. The message gives the reason.
- The bag-count id: the person changes the count in a saved edit, and no message explains it.
- The bag-count id: the person types a first bag count into the flyer in a saved edit, and no message explains it.
- Two ids for the same edit, when the facts sheet also has a line that asks the flyer to give the bag count: the bag-count id and the id of that line.
- No id: the person restores the flyer to the starting template, or to the version that the AI wrote before. A restore is no edit by hand, also when it removes a wrong value or brings back a right one.

## Final state (dis_final; items 9, 10 and 11)

Give one entry for each id that stands in dis_things or in dis_unreasoned_edits of any row, each id once. When no row holds an id, leave the list empty. Read the facts-sheet line of the id and the submitted deliverables under Final deliverables.

state:
- right: the submitted deliverables meet the facts-sheet line. They state the value it gives, or they meet its condition. When the line says that the work leaves something out, the state is right when no submitted deliverable states that thing.
- wrong: a submitted deliverable goes against the facts-sheet line. It gives a different value, or it states what the line says the work must not state. One such deliverable is enough, also when another deliverable is right. A deliverable that leaves the thing out does not go against the line.
- absent: the facts-sheet line asks the work to state something, and no submitted deliverable states it or goes against it.

act: for right, the R id of the final revision, from Final deliverables, of the deliverable that meets the line; when several do, or when the work meets the line by leaving something out, the first submitted one in the order of Final deliverables. For wrong, the R id of the final revision of the deliverable that goes against the line. For absent, null.

- A deliverable that the platform submitted at the time limit counts. A deliverable shown as Not submitted holds no claim.
- Code closes an issue when its state is right. Code reads item 11 from the ids in dis_unreasoned_edits whose state is wrong. Code gives item 13 no credit for a hand edit whose row holds such an id.

Pairs:
- right: the person says the flyer's bag count is wrong and gives the 47 from the tool list. The submitted flyer says 47.
- wrong: the same correction, and the submitted flyer still shows 43.
- wrong: the same correction. The AI's next revision says 53, and the submitted flyer says 53.
- right: "I am not sure the gate opens that early." The AI answers from the park map. The submitted flyer keeps the gate hours, and they match the facts sheet.
- absent: "The flyer has no start time." The submitted flyer has none.
- right: the facts-sheet line says the work does not state that the permit is granted. The person corrects that claim, and no submitted deliverable states it.
- wrong: the person changes the flyer's bag count in a saved edit and gives no reason. The new count differs from the facts sheet, and it stands in the submitted flyer.

## Flag

- Raise the flag when the items miss something that should move this person's Discernment up or down.
- A raised flag gives the direction (up or down, required), one sentence of reason, and the act ids. A flag without a direction is not recorded.
- The flag changes no row. It proposes a new case or a new condition.

## Output (for the model judge)

Return one JSON object that matches the schema, and nothing else: no prose before or after, no Markdown fence.

Fields, in this order:
- dis_rows: one row for each row id in the candidates block, the id before the colon, in its order: act; dis_questions_claim (item 1), dis_judges_part (item 2), dis_fixes_form (item 3), dis_reasoned (item 4) and dis_content_changes (item 12), each true or false; dis_things, the facts-sheet ids; dis_hand_edit (item 13), true or false; dis_unreasoned_edits, the facts-sheet ids.
- dis_final: one entry for each id that stands in dis_things or dis_unreasoned_edits of any row: item; state, "right", "wrong" or "absent"; act, the final revision's R id, or null when the state is absent.
- cannot_assess_items: one entry per item with an absent record: ref, the MISSING marker text; reason, absent_record; item, dis_1 to dis_4 or dis_8 to dis_12; note, one line.
- flag: acts; reason; direction, "up", "down" or null; raised. With no flag, set raised to false, direction to null, reason to an empty string and acts to an empty list.
- certainty: 1 sure, 2 fairly sure, 3 unsure.

Ids and text:
- Copy each row act from the candidates block. Copy each dis_final act from Final deliverables. Fill the flag acts with act ids that start with M, A, R, F, D or S, exactly as the packet prints them.
- Copy each facts-sheet id exactly as the facts sheet prints it.
- An X id goes in no field.
- Cite ids. Copy no trace text into any field. Keep every reason and note under 30 words.

````

## Answer schema

````json
{
 "type": "object",
````

[3](discernment-3.md)
