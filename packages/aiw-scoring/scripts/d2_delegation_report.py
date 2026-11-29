"""Delegation full-rule comparisons, list lengths and predeclared decision rule."""

from collections import Counter
from pathlib import Path

from d2_arms import PASSES

PAIRS = (("A", "B"), ("A", "library-cut"), ("B", "library-cut"))


def compare(pair: str, kind: str, item: str, values: list[tuple], total: int) -> dict:
    moved = [sid for sid, before, after in values if before != after]
    return dict(pair=pair, kind=kind, item=item, compared=len(values),
                agree=len(values) - len(moved), moved=len(moved), missing=total - len(values),
                up=(sum(after > before for _, before, after in values)
                    if kind == "level_v7_rule" else 0),
                down=(sum(after < before for _, before, after in values)
                      if kind == "level_v7_rule" else 0),
                session_ids=";".join(moved))


def delegation_tables(out: Path, manifest: dict, outcomes: dict, comparisons: list[dict]
                      ) -> tuple[list[dict], dict]:
    sessions = manifest["sessions"]
    total = len(sessions)
    for left in ("A", "B"):
        values = []
        for sid in sessions:
            a = outcomes.get((sid, left), {}).get("cell_full")
            b = outcomes.get((sid, "library-cut"), {}).get("cell")
            if a is not None and b is not None:
                values.append((sid, a["level"], b["level"]))
        comparisons.append(compare(f"{left}:library-cut", "level_v7_rule", "delegation",
                                   values, total))
    values = []
    del5 = {}
    for name in ("A", "B"):
        statuses = Counter(outcomes.get((sid, name), {}).get("cell_full", {}).get(
            "item_statuses", {}).get("del_5", "missing") for sid in sessions)
        del5[name] = {key: statuses[key] for key in
                      ("yes", "no", "cannot_assess", "not_applicable", "missing")}
        del5[name]["applies"] = sum(statuses[key] for key in ("yes", "no", "cannot_assess"))
    for sid in sessions:
        a = outcomes.get((sid, "A"), {}).get("cell_full")
        b = outcomes.get((sid, "B"), {}).get("cell_full")
        if a is not None and b is not None:
            values.append((sid, a["item_statuses"]["del_5"], b["item_statuses"]["del_5"]))
    comparisons.append(compare("A:B", "item_status", "del_5", values, total))

    fields = sorted({key for row in outcomes.values() if row.get("cell") is not None
                     for key, value in row["cell"]["raw_answer"].items()
                     if key.startswith("del_") and isinstance(value, list)
                     and key not in {"del_ai_step_fails", "del_reassigns"}})
    lists = []
    for left, right in PAIRS:
        for field in fields:
            for applies in (0, 1):
                paired, group = [], []
                for sid in sessions:
                    a = outcomes.get((sid, left), {}).get("cell")
                    b = outcomes.get((sid, right), {}).get("cell")
                    full = [outcomes.get((sid, name), {}).get("cell_full") for name in ("A", "B")]
                    if a is None or b is None or any(cell is None for cell in full):
                        continue
                    active = any(cell["item_statuses"]["del_5"] != "not_applicable"
                                 for cell in full)
                    paired.append(sid)
                    if active == bool(applies):
                        group.append((sid, len(a["raw_answer"][field]),
                                      len(b["raw_answer"][field])))
                moved = [sid for sid, a, b in group if a != b]
                lists.append(dict(pair=f"{left}:{right}", item=field, del_5_applies=applies,
                                  compared=len(paired), missing=total - len(paired),
                                  in_group=len(group), moved=len(moved),
                                  up=sum(b > a for _, a, b in group),
                                  down=sum(b < a for _, a, b in group),
                                  session_ids=";".join(moved)))

    failed = dict.fromkeys(("score-cut", "library-cut"), 0)
    failed_per_pass = dict.fromkeys(PASSES, 0)
    stopped = []
    for sid in sessions:
        for name, arm in PASSES.items():
            row = outcomes.get((sid, name))
            if row is None or row.get("retry_pending"):
                stopped.append(dict(session_id=sid, pass_name=name))
            if row is not None:
                tries = row.get("earlier_failed_tries", 0)
                tries += int(row["cell"] is None and not row.get("retry_pending"))
                failed[arm] += tries
                failed_per_pass[name] += tries
    levels = {row["pair"]: row for row in comparisons if row["kind"] == "level"}
    complete = (all(row["compared"] == total for row in levels.values()) and total > 0
                and all(del5[name]["missing"] == 0 for name in ("A", "B")))
    active_lists = {(row["item"], row["pair"]): row for row in lists if row["del_5_applies"]}
    shared_loss = any(
        all(active_lists[field, f"{name}:library-cut"][direction]
            > active_lists[field, "A:B"]["moved"] for name in ("A", "B"))
        for field in fields for direction in ("down", "up")
    )
    agreement = {pair: row["agree"] for pair, row in levels.items()}
    judge_loss = any(agreement["A:B"] - agreement[f"{name}:library-cut"] > 4 for name in ("A", "B"))
    primary = dict(margin_sessions=4, agreement_sessions=agreement,
                   del_5_list_loss=int(shared_loss),
                   decision="incomplete" if not complete else
                   "prompt_work" if judge_loss or shared_loss else "v8_unchanged")
    failures = Counter(row["failure"] for row in outcomes.values()
                       if row["cell"] is None and not row.get("retry_pending"))
    summary = dict(del_5=del5, failed_tries_per_arm=failed,
                   failed_tries_per_pass=failed_per_pass, stopped_passes=stopped,
                   pending_passes=len(stopped), failed_passes=sum(failures.values()),
                   failure_codes=dict(failures),
                   primary_measure=primary,
                   limits=[
                       "The arms are Recovery Day units, not the Acme HR bundle.",
                       "The live run uses the lab transport, not the production stream.",
                       "Four of 80 is a coarse margin.",
                   ],
                   decision_rule=(
                       "Prompt work if A:library-cut or B:library-cut level agreement is more than "
                       "4 sessions below A:B over 80 sessions. "
                       "For one Delegation list field, in the del_5 group, A:library-cut and "
                       "B:library-cut each have more sessions with a shorter list (down) than A:B "
                       "has sessions with a changed list (moved, either direction). "
                       "For one Delegation list field, in the del_5 group, A:library-cut and "
                       "B:library-cut each have more sessions with a longer list (up) than A:B "
                       "has sessions with a changed list (moved, either direction). "
                       "Either one triggers prompt_work. Otherwise v8 goes forward unchanged."
                   ))
    return lists, summary
