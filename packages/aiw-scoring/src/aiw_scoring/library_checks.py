"""Entry selection metadata derived from the compiled rubric, with entry error context."""

from contextlib import contextmanager

from aiw_scoring.library_selection import GATE_PARENTS
from aiw_scoring.rubric import RubricError


@contextmanager
def entry_context(identity):
    try:
        yield
    except RubricError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise RubricError(f"library_entry_invalid:{identity}:{exc}") from exc


def check_entry_selection(entry, spec, schemas) -> None:
    identity = entry["id"]
    parent = entry["parent_id"] if entry["kind"] == "graded_step" else identity
    row = next((row for row in (*spec.specification["items"], *spec.specification["gates"])
                if row["id"] == parent), None)
    if row is None:
        raise RubricError(f"library_entry_unknown:{identity}")
    definitions = spec.specification["sources"]
    names = [name for name in (row["source"], row.get("exclude_source")) if name in definitions]
    position = 0
    while position < len(names):
        for name in definitions[names[position]].get("depends_on", ()):
            if name not in names:
                names.append(name)
        position += 1
    judge = [name for name in names if definitions[name]["origin"] == "judge"]
    fields = [name for name in judge if name in schemas[row["dimension"]]["properties"]]
    profiles = [name for name, profile in spec.policies["item_profiles"].items()
                if row.get("tier_policy") and all(row.get(key) == value
                                                  for key, value in profile.items())]
    facts_field = None
    if row.get("activation") == "must_not_share" or identity in GATE_PARENTS:
        facts_field = "must_not_share"
    elif entry["kind"] == "code_fault":
        facts_field = row.get("facts_field")
    trigger = {"facts_field": facts_field, "when": "nonempty"} if facts_field else None
    expected = dict(sources=set(names), judge_sources=judge, schema_fields=fields,
                    tier_profiles=profiles, trigger=trigger)
    actual = dict(sources=set(entry["policy"]["sources"]),
                  judge_sources=entry["judge_sources"], schema_fields=entry["schema_fields"],
                  tier_profiles=entry["policy"]["tier_profiles"], trigger=entry["trigger"])
    for field, value in expected.items():
        if actual[field] != value:
            raise RubricError(f"library_entry_selection_mismatch:{identity}:{field}")
