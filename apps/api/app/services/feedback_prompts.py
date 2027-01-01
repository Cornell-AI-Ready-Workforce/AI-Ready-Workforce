"""Steps chat tip prompts and provider schema expansion."""
from app.services.feedback_prose import WRITING_STANDARD, writing_standard

CHECK_TIMING = " When a credit condition depends on the AI's first change to a file, take the order from each message's window and ai_changed_files."
REPAIR_TIMING = " When a credit condition depends on the AI's first change to a file, use each message's window and ai_changed_files to find such a point."
STEPS_CHAT_VERSION = "steps_chat_v1"

WINDOW_DEFINITION = "Window: setup means before the AI changed any file. Later means it had changed at least one file. A later message can still precede the first change to another file. Each message’s ai_changed_files lists the submitted files the AI had already changed when the person sent it. Use the list to answer about a particular file."

EVIDENCE_DEFINITIONS = '''Request: a message from the person to the AI. It shows what the person asked for, not what happened next.
Clicked option: a message the person sent by clicking one of the options the AI offered in a question. It carries answers (the question's message id) and answer_kind clicked_option. When you cite a clicked option, say that the person chose it from the AI's options.
Answer: a message from the AI.
Change: a difference between two revisions of a document, or the final document. Only a revision or the final document shows that something changed.
Open event: a file was opened. It does not show that the file was checked.
Fact: a subject, a value and, where it matters, a unit and a time, as the source states them. A duration in the {primary_label} is not the maximum the source allows.
Gap: a required fact, stated by a concrete requirement in the person’s message or a source body, that the submitted final document leaves out or states incorrectly; a requirement found only in task_prompt does not make a gap.
Move rule: the sentence in moves[].rule that says what earns the move.
Exact span: a substring copied without change from one message, revision, source or document in the evidence.'''

_RULE_MET = '''rule_met: pass when the message, sent at a point in this conversation where the move's rule could be met, would earn the move under moves[].rule; fail when it would not; not_applicable for a kind action tip.''' + CHECK_TIMING

_NEW_CONTENT = ''' For des_3 only, the person adds specific content or a value beyond what the task brief gives or requires. This can be an unrequested detail from a source.'''

TIP_CHECK_EXAMPLES = '''Science fair scenario, not this task.
Tip, kind message: "The plan lists 14 tables. Check that against the booking sheet." The booking sheet shows 12 tables and the final plan says 14; the move needs a named value and a source. rule_met pass; meaning_supported pass; options_allowed not_applicable; gap_exists not_applicable; failed_conditions empty.
Tip, kind message: "Check the numbers." No value and no source named, so the message would not earn the move. rule_met fail; failed_conditions: "names no value and no source to check against".
Tip, kind message: "The plan leaves out the safety briefing." The person asks for a safety briefing, and the final document states the briefing as required. gap_exists fail; failed_conditions: "the final document states the safety briefing the person asks for".
Tip, kind message: "Hold the fair in the library instead." The brief offers the gym and the cafeteria only. options_allowed fail; failed_conditions: "the library is not an option the brief offers; the brief offers the gym and the cafeteria".'''

TIP_CHECK_OUTPUT_DESCRIPTION = '''checks: one entry per tip, in the same order, with the tip's move_id.
rule_met, meaning_supported, options_allowed, gap_exists: pass, fail or not_applicable as defined.
failed_conditions: one short phrase for each question that failed, naming what was missing or wrong. Empty when nothing failed.
evidence_refs: list each single-record quote with its ID, plus any gap evidence; leave empty if all checks are not_applicable.'''
TIP_CHECK_REQUEST = 'Check every tip. Answer with one JSON object that matches the schema.'


def _tip_check_prompt(rule_met: str) -> str:
    rules = "\n".join((
        'You check proposed feedback tips against the evidence. For each tip, answer four closed questions. You do not rewrite the tip.',
        rule_met,
        '''meaning_supported: pass when every fact in the tip keeps the source's subject, value, unit and time; fail when a fact is changed, invented, or used as the wrong kind of value; not_applicable when the tip states no fact.
options_allowed: pass when every alternative the tip proposes is one the task brief, the {primary_source_label} or the sources offer for that decision; fail when it proposes one they do not offer; not_applicable when the tip proposes no alternative.
gap_exists: pass when a concrete requirement in the person’s message or a source body calls for the fact the tip names and the submitted final document leaves it out or states it incorrectly; quote the requirement, and when the fact is stated incorrectly also quote the incorrect text from the final document; when the fact is left out, the requirement quote is enough. Fail when the final document states the fact correctly, when neither the person nor a source states the requirement, when the requirement appears only in task_prompt, or when the bundle does not support the gap the tip claims; a source shown only by its title shows its title, not its contents. A fail needs no requirement quote, and when no requirement exists, cite none. not_applicable when the tip names no gap.
For each question that fails, write one short phrase that says what was missing or wrong, so that a writer can fix the tip from your phrase alone.
Copy every span in evidence_refs verbatim and contiguously from one record: a message, source, revision (including earlier revisions), or final document. Cite a final document by its revision_id or slot_id. An earlier revision proves only what the text once said, not what the current submission says or what the task required. Never use the grading fields move_id, moves[].rule, or task_prompt as quotations or citations, though documentary evidence of actual workplace rules may be quoted and cited. A title covers only itself. A demonstrated gap needs an exact requirement quoted from the person’s message or a source body; if the final document is wrong, also quote the incorrect final text. An omission has no quote, so cite only the requirement.
Use only the evidence. Answer with one JSON object that matches the schema.''',
    ))
    return "\n".join(("## Rules", rules, "## Definitions", EVIDENCE_DEFINITIONS, WINDOW_DEFINITION,
                      "## Examples", TIP_CHECK_EXAMPLES, "## Output", TIP_CHECK_OUTPUT_DESCRIPTION))


STEPS_TIP_CHECK_PROMPT = _tip_check_prompt(_RULE_MET)
STEPS_NEW_CONTENT_CHECK_PROMPT = _tip_check_prompt(_RULE_MET + _NEW_CONTENT)


def steps_tip_check_prompt(tips, *, any_time: bool) -> str:
    new_content = any(tip.move_id == "des_3" for tip in tips)
    prompt = STEPS_NEW_CONTENT_CHECK_PROMPT if new_content else STEPS_TIP_CHECK_PROMPT
    return prompt.replace(CHECK_TIMING, "") if any_time else prompt

TIP_REPAIR_RULES = '''You rewrite feedback tips that failed a check. Keep each tip's move_id and kind. Do not add a tip and do not drop one.
Keep a concrete example of the action. Use the task details to show what to check, ask or decide and when. A claim about an error still in the work needs the submitted file and the requirement. Respect credit_conditions and leave system_set_fields alone.
Each entry in failed_tips holds the tip, its failure codes in failures, the checker's notes on what was missing or wrong in checker_notes, and the checker's spans from the evidence in checker_refs. Read the notes first: they say what to change. Fix every failure.
Failure codes:
rule_met: the message would not earn its move under moves[].rule. Write a message that meets the rule at a point in this conversation.''' + REPAIR_TIMING + '''
meaning_supported: a fact does not match its source. State the fact as the source states it, with its subject, value, unit and time.
options_allowed: the tip proposes an option the task does not offer. Propose only an option the brief, the {primary_source_label} or the sources offer.
checker_notes: the checker found a fault and wrote it in checker_notes. Fix what the note says.
fact_ref: a fact reference is not an exact span of a source, a message, a revision or a final document. Copy the span without change.
quote: a double-quoted span in the tip is not an exact span of a message, a revision, a source or a final document, or it holds an email address or a URL. Copy a span without change from the evidence, or remove the quotation marks and say it in your own words.
unsupported_token: a number or a name in the tip is not in the evidence. Use only numbers and names from the evidence.
Use only the evidence. Answer with one JSON object that matches the schema.'''

TIP_REPAIR_EXAMPLES = '''Science fair scenario, not this task.
tip, kind message, right: message "The schedule says 1:30 and the note says 2 pm. Check which is right and fix the other one."
tip, kind action, right: action "Open the schedule and the note after the AI's last change and read both before you submit."
Failed tip, kind message: "Check the numbers." failures: rule_met. checker_notes: "names no value and no source to check against". Rewritten: "The plan lists 14 tables. Check that against the booking sheet."
Failed tip, kind message: "The price list says $4.50 per fruit cup; check the total." failures: meaning_supported. checker_notes: "the price list says $4.20 per fruit cup, not $4.50". Rewritten: "The price list says $4.20 per fruit cup. Check the total against it."
'''

TIP_REPAIR_OUTPUT_DESCRIPTION = '''tips: one entry per failed tip, in the same order, with the same fields as a tip: move_id, kind, message, action, priority_reason, fact_refs. Copy move_id and kind from failed_tips[].tip. fact_refs: for each number, name, date, or rule in the revised tip, give an exact contiguous span from one message, source, revision (including earlier revisions, when history is available), or final document, with its ID. Never use the grading fields move_id, moves[].rule, or task_prompt as quotations or citations, though documentary evidence of actual workplace rules may be quoted and cited. A title covers only itself.'''
TIP_REPAIR_REQUEST = 'Rewrite every failed tip. Answer with one JSON object that matches the schema.'

STEPS_TIP_REPAIR_PROMPT = "\n".join(("## Rules", TIP_REPAIR_RULES, WRITING_STANDARD,
                                    "## Definitions", EVIDENCE_DEFINITIONS, WINDOW_DEFINITION, "## Examples", TIP_REPAIR_EXAMPLES,
                                    "## Output", TIP_REPAIR_OUTPUT_DESCRIPTION))


def steps_tip_repair_prompt(bundle) -> str:
    if not bundle.get("description_any_time"):
        return STEPS_TIP_REPAIR_PROMPT
    prompt = STEPS_TIP_REPAIR_PROMPT.replace(REPAIR_TIMING, "")
    return prompt.replace(WRITING_STANDARD, writing_standard(True))


def inline_schema(schema: dict, *, primary_label: str = 'plan') -> dict:
    """Inline the finite Pydantic response schemas for strict provider output."""
    definitions = schema.get("$defs", {})

    def expand(value):
        if isinstance(value, list):
            return [expand(item) for item in value]
        if not isinstance(value, dict):
            return value
        if "$ref" in value:
            return expand({**definitions[value["$ref"].rsplit("/", 1)[-1]],
                           **{key: child for key, child in value.items() if key != "$ref"}})
        return {key: (child.replace('{primary_label}', primary_label)
                      if key == 'description' and isinstance(child, str)
                      else {name: expand(prop) for name, prop in child.items()} if key == "properties" else expand(child))
                for key, child in value.items() if key not in {"$defs", "title", "format", "default"}}

    return expand(schema)
