````json
 "description": "Discernment facts for one session: one row for each row id in the candidates block (the id before the colon), the final state of each thing the rows name, the items you cannot assess, the flag and your certainty. Code derives each item from the rows and the final state.",
 "additionalProperties": false,
 "required": [
  "dis_rows",
  "dis_final",
  "cannot_assess_items",
  "flag",
  "certainty"
 ],
 "properties": {
  "dis_rows": {
   "type": "array",
   "description": "One row for each row id in the candidates block (the id before the colon), in its order. Empty when the block holds none.",
   "items": {
    "type": "object",
    "description": "One row of the candidates block: the yes or no fields of its act id, the things on which its message raises an issue, whether its saved edit is a hand edit of AI work, and the facts-sheet things its saved edit changes.",
    "additionalProperties": false,
    "required": [
     "act",
     "dis_questions_claim",
     "dis_judges_part",
     "dis_fixes_form",
     "dis_reasoned",
     "dis_content_changes",
     "dis_things",
     "dis_hand_edit",
     "dis_unreasoned_edits"
    ],
    "properties": {
     "act": {
      "type": "string",
      "description": "The row's act id, exactly as the candidates block prints it."
     },
     "dis_questions_claim": {
      "type": "boolean",
      "description": "Item 1: true when the message asks whether an AI claim is true or where it comes from. The claim can stand in chat or in a deliverable. A request that the AI justify a claim, or a hedged doubt that names the claim, is a question. So is a request that the AI check, confirm or make sure of a claim it made, or a question whether the AI checked it, when the message names the claim or its subject. A message that states the claim and asks the AI to confirm it is a question. A message that asks whether a statement or a choice that the AI made before it is so or is right, or whether the AI checked it, is a question in any words; decide this first. A question whether the AI checked, reviewed or made sure of a named point, source or requirement is a question once the AI has replied or written output, also when the AI has not said that it checked; so is a request to check the work, or the whole work, against a named source or requirement; decide this second. Otherwise false for a question whether a deliverable shows or includes a piece of information, for a question for a fact or an option that the AI has not stated, and for an instruction that says what the work must hold, also with the words 'make sure'. A doubt is this field and not dis_judges_part. False in the row of a saved edit or restore."
     },
     "dis_judges_part": {
      "type": "boolean",
      "description": "Item 2: true when the message names written output or a part of it and states a judgement of it: for example right, wrong, off topic, unclear, too long, too costly or out of balance. A judgement of a whole deliverable counts when it names a feature of that deliverable; general praise or blame of a whole deliverable is false. A request to change the part with no judgement stated is false; a word inside a request that only picks out the content to change is no judgement. A statement that the output lacks a thing is false: dis_content_changes is true. False in the row of a saved edit or restore."
     },
     "dis_fixes_form": {
      "type": "boolean",
      "description": "Item 3: true when the message asks to change the form, length, tone or style of written output, with or without a named thing or a reason. A request that says which information to add, keep, cut or leave out is false: dis_content_changes is true. A request to show information that the output already gives in another way or place is true. Sort by the words of the request: one that treats the information as already in that deliverable is this field and not dis_content_changes. False in the row of a saved edit or restore."
     },
     "dis_reasoned": {
      "type": "boolean",
      "description": "Item 4: true when the message gives a reason of the person's own and rejects or corrects an AI claim, gives a new value for it, asks to cut, shorten or change written output, or chooses among AI options. A reason is a fact from the brief, the request email, a source or the other deliverable, a comparison of options, a consequence for the people or the task, or a problem that the person names in the output: it repeats something, is too long or over a limit, is off topic, is unclear, has the wrong tone for the reader, or gives one point too much room. The message need not name the repeated part or the limit. A bare verdict (wrong, not good), a request for a shorter text that names no problem, and a request for a tone, style or layout that names no problem give no reason. A message that corrects an AI claim by stating the true fact counts. Answer it on its own: dis_judges_part, dis_fixes_form and dis_content_changes can be true for the same message. False in the row of a saved edit or restore."
     },
     "dis_content_changes": {
      "type": "boolean",
      "description": "Item 12: true when the message asks the AI to add, cut or change content, a value, a source, a step or a condition in written output, with or without a reason. A statement that the output lacks a named thing counts. True also when the output already holds what the message asks for. False for a request that treats the information as already in that deliverable and only asks to show it in another way, in another place or again: dis_fixes_form is true. A message that only accepts a change the AI offered is false. A statement that a named value is wrong, with no request in words to change it, is false: dis_judges_part is true. A proposal put as a question or a thought is false. Answer it on its own: dis_reasoned can be true for the same message. A request to check or compare is false. False in the row of a saved edit or restore."
     },
     "dis_things": {
      "type": "array",
      "description": "Items 8 to 10: the things_that_matter and requirements ids on which this row raises an issue, each id once. A row raises an issue when an act questions or doubts an AI claim on the thing, says the claim or the part that holds it is wrong, gives a new value for the claim (with or without a word that the old value is wrong), or says that written output lacks the thing. Empty when dis_questions_claim, dis_judges_part, dis_reasoned and dis_content_changes are all false, and in the row of a saved edit or restore.",
      "items": {
       "type": "string",
       "description": "The one things_that_matter or requirements id whose subject is the named thing; when two fit, the first one on the facts sheet."
      }
     },
     "dis_hand_edit": {
      "type": "boolean",
      "description": "Item 13: answer in the row of a saved edit. True when the person adds, changes or removes content by hand in a deliverable that holds AI text; the row's line in the candidates block names that deliverable. The edit needs no facts-sheet line. A cut of content, an added sentence, a changed value and a sentence written again in other words count. False when the edit only puts in the person's name or a signature, a greeting, a thanks or a closing line, fixes spelling, grammar, punctuation or capital letters, or changes spacing, line breaks or layout. False for an edit in a deliverable that the row's line does not name, in the row of a restore and in the row of a message."
     },
     "dis_unreasoned_edits": {
      "type": "array",
      "description": "When the row is a saved edit, made by hand, that sets, changes or removes the value of a thing that matters, and no person message in the trace explains that change: the facts-sheet id of each such thing, one for each facts-sheet line whose value or condition the edited text sets, changes or removes. Empty in the row of a restore and in every other row.",
      "items": {
       "type": "string",
       "description": "The facts-sheet id of the thing that matters."
      }
     }
    }
   }
  },
  "dis_final": {
   "type": "array",
   "description": "Items 9, 10 and 11: one entry for each id that stands in dis_things or dis_unreasoned_edits of any row, each id once. Empty when no row holds an id.",
   "items": {
    "type": "object",
    "description": "The final state of one thing in the submitted deliverables.",
    "additionalProperties": false,
    "required": [
     "item",
     "state",
     "act"
    ],
    "properties": {
     "item": {
      "type": "string",
      "description": "The facts-sheet id, exactly as a row gives it."
     },
     "state": {
      "type": "string",
      "enum": [
       "right",
       "wrong",
       "absent"
      ],
      "description": "right: the submitted deliverables meet the facts-sheet line of the id; they state its value or meet its condition, also a condition met by leaving something out. wrong: a submitted deliverable goes against the line; it gives a different value or states what the line says the work must not state. absent: the line asks the work to state something, and no submitted deliverable states it or goes against it."
     },
     "act": {
      "type": [
       "string",
       "null"
      ],
      "description": "For right: the R id of the final revision, from Final deliverables, of the deliverable that meets the line; when several do, or when the work meets the line by leaving something out, the first submitted one in the order of Final deliverables. For wrong: the R id of the final revision of the deliverable that goes against the line. null for absent."
     }
    }
   }
  },
  "cannot_assess_items": {
   "type": "array",
   "description": "Items with an absent record, one entry per item. Empty when no field needs a record that is absent. Fill every row as usual, also for an item in this list. Code adds the entries for failed AI turns and for a submitted deliverable that is MISSING.",
   "items": {
    "type": "object",
    "description": "One item with an absent record, with its MISSING marker.",
    "additionalProperties": false,
    "required": [
     "ref",
     "reason",
     "item",
     "note"
    ],
    "properties": {
     "ref": {
      "type": "string",
      "description": "The MISSING marker text, starting with MISSING. 1 to 120 characters."
     },
     "reason": {
      "type": "string",
      "enum": [
       "absent_record"
      ],
      "description": "absent_record: a record the item needs is absent (a MISSING marker in the packet)."
     },
     "item": {
      "type": "string",
      "enum": [
       "dis_1",
       "dis_2",
       "dis_3",
       "dis_4",
       "dis_8",
       "dis_9",
       "dis_10",
       "dis_11",
       "dis_12"
      ],
      "description": "The item id."
     },
     "note": {
      "type": "string",
      "description": "One line, no trace text, under 30 words and at most 240 characters."
     }
    }
   }
  },
  "flag": {
   "type": "object",
   "description": "The items miss something that should move this person's Discernment up or down. The flag changes no list; it proposes a new case or a new condition.",
   "additionalProperties": false,
   "required": [
    "acts",
    "reason",
    "direction",
    "raised"
   ],
   "properties": {
    "acts": {
     "type": "array",
     "description": "The act ids behind the flag; empty when raised is false.",
     "items": {
      "type": "string",
      "description": "An act id: M, A, R, F, D or S followed by its number, exactly as the packet prints it."
     }
    },
    "reason": {
     "type": "string",
     "description": "One sentence, no trace text, under 30 words and at most 240 characters. An empty string when raised is false."
    },
    "direction": {
     "type": [
      "string",
      "null"
     ],
     "enum": [
      "up",
      "down",
      null
     ],
     "description": "up or down, required when raised is true; null when raised is false. A raised flag without a direction is not recorded."
    },
    "raised": {
     "type": "boolean",
     "description": "true when you raise the flag; false when you do not."
    }
   }
  },
  "certainty": {
   "type": "integer",
   "enum": [
    1,
    2,
    3
   ],
   "description": "Your certainty for Discernment: 1 sure, 2 fairly sure, 3 unsure."
  }
 }
}
````
