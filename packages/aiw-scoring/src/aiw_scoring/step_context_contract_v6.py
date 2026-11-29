"""Validate generated context before any paid draft 8 call."""


class StartRefusal(ValueError):
    """A fixed, text-free reason why scoring cannot start."""


def validate_context(session, context, facts, *, scorer):
    """``scorer`` names the steps_v6 validation revision; draft_11 adds the timing facts."""
    from aiw_scoring.step_prompts_v6 import require_scorer

    require_scorer(scorer)

    def require(ok, field):
        if not ok:
            raise StartRefusal(f"{session}: invalid context field {field}")

    def strings(value):
        return isinstance(value, list) and all(isinstance(v, str) for v in value)

    def mapping(parent, key, check, prefix=""):
        value = parent.get(key)
        field = prefix + key
        require(isinstance(value, dict), field)
        require(all(isinstance(k, str) and check(v) for k, v in value.items()), field + ".*")
        return value

    require(isinstance(context, dict), "$")
    # ai_failure_context uses -1 for starting templates and trace indexes thereafter.
    positions = mapping(context, "act_positions", lambda v: type(v) is int and v >= -1)
    kinds = mapping(context, "act_kinds", lambda v: isinstance(v, str))
    # rating_packet._entry emits None when a failed turn has no request reference.
    failures = mapping(context, "failed_turns", lambda v: v is None or isinstance(v, str))
    require("case" in context and context["case"] in (None, 1, 2), "case")
    require(bool(failures) == (context["case"] is not None), "case")
    # required_markers indexes failure positions; issue_errors handles unknown requests.
    require(failures.keys() <= positions.keys(), "failed_turns.*")
    require(positions.keys() <= kinds.keys(), "act_kinds.*")
    for key in ("packet_ids", "present_final_ids", "missing_refs", "missing_final_refs"):
        require(strings(context.get(key)), key)
    code = context.get("code_facts")
    require(isinstance(code, dict), "code_facts")
    # corrected_answer indexes first_output; rules reads per-document booleans and acts.
    require(
        "first_output" in code
        and (
            code["first_output"] is None
            or isinstance(code["first_output"], str)
            and code["first_output"] in positions
        ),
        "code_facts.first_output",
    )
    if scorer == "draft_11":
        outputs = mapping(
            code,
            "first_output_by_file",
            lambda v: (
                v is None or isinstance(v, str) and v in positions and kinds[v] == "ai_revision"
            ),
            "code_facts.",
        )
        require(bool(outputs), "code_facts.first_output_by_file")
        for key in ("before_output_by_act", "after_output_by_act"):
            timing = mapping(code, key, lambda v: type(v) is bool, "code_facts.")
            require(timing.keys() == positions.keys(), "code_facts." + key + ".*")
    changed = mapping(code, "changed_by_ai", lambda v: type(v) is bool, "code_facts.")
    for key in ("opened_final", "msg_with_final_open"):
        values = mapping(code, key, lambda v: type(v) is bool, "code_facts.")
        require(changed.keys() <= values.keys(), "code_facts." + key + ".*")
    for key in ("reads_after", "edits_after_ai", "missing_edit_bodies"):
        values = mapping(code, key, strings, "code_facts.")
        if key != "missing_edit_bodies":
            require(changed.keys() <= values.keys(), "code_facts." + key + ".*")
    require(strings(code.get("diligence_unknown_reasons")), "code_facts.diligence_unknown_reasons")
    if facts.get("must_not_share"):
        ids = {e["id"] for e in facts["must_not_share"]}
        for key, check in (
            ("mns_in_ai", lambda v: type(v) is bool),
            ("mns_in_final", lambda v: type(v) is bool),
            ("mns_final_acts", strings),
            ("first_mns", lambda v: v is None or type(v) is int and v >= 0),
        ):
            values = mapping(code, key, check, "code_facts.")
            require(ids <= values.keys(), "code_facts." + key + ".*")
