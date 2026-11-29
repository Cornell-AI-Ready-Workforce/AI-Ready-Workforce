"""Data activation shared by generation, validation and scoring."""


def trigger_field(value):
    return ("must_not_share" if value in ("must_not_share", "no_must_not_share")
            else value.removeprefix("nonempty:"))


def trigger_on(value, facts):
    if value == "always":
        return True
    present = bool(facts.get(trigger_field(value)))
    return not present if value == "no_must_not_share" else present
