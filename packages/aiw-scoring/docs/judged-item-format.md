# Judged unit items: text format

A judged item is one binary item that a scoring unit adds with its own judge text. The judge fills one list of person act ids. Code gives yes when the list holds an act that passes the item filters, and no when it holds none. The unit holds three files for the item: the judge text, the Output line and the property. The item's row in the unit's wording file holds the card question and the feedback phrase. This file sets only the form of the texts.

## Ids and profiles

- Item id: the dimension prefix (`des`, `del`, `dis` or `dil`), an underscore and a number from 101 up. Give each judged item in a unit its own number.
- Field: the dimension prefix, an underscore and a short noun in lower case, for example `des_ai_role`. Use a name that no snapshot source, no retired field and no other unit item uses.
- Source profile: `act_ids_none_person` (wire `act_ids`: a list of act-id strings) or `act_rows_none_person` (wire `act_rows`: a list of `{"act"}` objects). Use `act_ids` for Description and `act_rows` for the other dimensions, as their lists do.
- Item profile: an existing profile with reduce `nonempty` and applicability `always`. A Description item takes `nonempty_standard_pending_then_majority` (File timing before the AI writes the file). A Discernment item under File timing takes `nonempty_failed_turn_inherit_always`. A new item starts as a hard guess.

## Judge text

Line 1 is the heading. Use this form exactly:

`### Item <number>. <card question> (<field>)`

The number is the number in the item id. The title is the card question, word for word. The parentheses hold the field. The heading is the only line that starts with `#`.

Write the body in this order, with no blank line inside a block:

1. A blank line, then the act paragraph. Start it with "List each act ..." and name the person act and the trace entry that holds it (an M message; an R, F or D entry only when the profile filter lets it count). Add "File timing applies (Borders)." for a Description or Discernment item. End with "For the cannot-assess list, this item is <id>."
2. The test line: "- Test on words alone: ...". It states the one call that the judge makes, in words the trace shows. It settles every case that the act paragraph leaves open.
3. Border lines, one per neighbour: "- A ... goes to item <number>, not here." Name only items that the unit keeps. Change no shared text: a line in this item settles the case for this item alone.
4. The overlap line, when the act can also fit another list: "- The act can also count in other items, such as item <number> ...".
5. The pairs, 4 to 7 lines. Use these line starts:
   - "- In the list: ..."
   - "- In this list and in item <number>: ..."
   - "- In item <number>, not here: ..."
   - "- In no list of this item: ..."
   - "- In <dimension>, not here: ..." for an act that File timing sends to the other dimension.
   After a pair that is not in the list, give the reason in one short sentence.

Pairs use the dimension's invented task: the park cleanup, with the flyer and the sign-up form as deliverables. Use values that no pair outside this item uses. Check every value against all live facts sheets, briefs, request emails and starting files. Change a value that collides.

Evidence: the list holds act ids only, exactly as the packet prints them. The item text asks for no quote, no reason, no count and no certainty. The Output section of the dimension prompt sets the id rules.

Each item tests one observable act. The act paragraph and the test line make every call on words alone. Write no trap, no planted value and no item that only narration or a hand edit can pass. Read no other dimension's answers. Keep the judge text under 2,500 bytes.

## Output line

One line, in the form of the dimension's other list lines:

- `act_ids`: `- <field> (item <number>): a list of act ids.`
- `act_rows`: `- <field> (item <number>): act, one act id per entry.`

Code puts the line at the dimension's Output insert point.

## Property

The file holds the property object alone, not keyed by the field. Copy the shape of the wire:

- `act_ids`: `{"type": "array", "description": "...", "items": {"type": "string", "description": "An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."}}`
- `act_rows`: `{"type": "array", "description": "...", "items": {"type": "object", "description": "One act.", "additionalProperties": false, "required": ["act"], "properties": {"act": {"type": "string", "description": "The act id. An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."}}}}`

Write the description in this order: "Item <number>: acts that <act>." Then one sentence per border that the judge text sets, naming the other list by its field. Then, for Description, "File timing applies: list an act when at least one of its message files is work the AI has not written; otherwise it goes to Discernment." End with "Empty when no act does this." Give no pairs. Keep it under 500 characters.

## Card question

The card question is the heading title. Start with a verb in the present tense, third person ("Gives", "Names"). Use plain words. Give no item number, no field, no trace ids and no rubric terms such as File timing. End with no full stop. Keep it under 90 characters.

## Feedback phrase

The phrase completes "In this task you ___." Start with the past-tense verb, in lower case. Say what the question checks, in the person's voice ("you", "your"). Give no level, score, tier or certainty. End with no full stop. Keep it under 80 characters.

## Files

- Every file is UTF-8 with straight quotes.
- `judge.txt` and `output_line.txt` end with one newline. Code strips that newline before it joins or compares the text.
- `property.json` is one JSON object.
- `item.json` names the id, the dimension, the kind (`binary`), the field and the three file names.
