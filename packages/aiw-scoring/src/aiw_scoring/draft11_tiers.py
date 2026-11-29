"""L433 frozen tier receipts and deterministic draft 10 item remapping."""

import hashlib
import json
import re
from copy import deepcopy
from pathlib import Path

from aiw_scoring.rating_packet import parse_packet
from aiw_scoring.step_context import ai_failure_context
from aiw_scoring.step_timing_v11 import file_timing

REMOVED_ITEMS = frozenset(
    "del_1 del_2 del_3 del_4 del_7 del_8 des_4 des_5 des_7 des_8 des_9 "
    "des_14 des_17 dis_5 dis_6 dis_7 dil_3".split()
)
NARROW = ("des_2", "des_3", "des_6", "des_10", "des_11", "des_13", "des_16", "des_20")
PENDING_ITEMS = frozenset((*NARROW, "dil_1"))
TO_SHAPE = ("des_6", "des_8")
TO_CONTENT = ("des_3", "des_4", "des_5", "des_10", "des_11", "des_16")
CHANGED_ITEMS = frozenset(("dis_3", "dis_12"))
FILENAME = "draft11_tiers.json"


def scored_item_ids():
    from aiw_scoring.step_items_v6 import ITEMS

    ids = {item for values in ITEMS.values() for item in values} - {"dis_8_10"}
    return frozenset(
        (ids | {"des_20", "dis_8", "dis_9", "dis_10", "dis_12", "dil_4"}) - REMOVED_ITEMS
    )


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"draft11_duplicate_tier_key: {key}")
        result[key] = value
    return result


def load_frozen_tiers(path: Path, *, required_items=(), allow_pending=False) -> dict[str, dict]:
    """Reject missing, modified or malformed tier artifacts; never estimate live tiers."""
    path = Path(path)
    raw = path.read_bytes()
    receipt = path.with_suffix(path.suffix + ".sha256").read_text().split()
    if len(receipt) != 2 or receipt[1] != path.name:
        raise ValueError("draft11_tiers_receipt_invalid")
    if hashlib.sha256(raw).hexdigest() != receipt[0]:
        raise ValueError("draft11_tiers_hash_mismatch")
    rows = json.loads(raw, object_pairs_hook=_unique)
    validate_tiers(rows, allow_pending=allow_pending)
    if not set(required_items) <= rows.keys():
        raise ValueError("draft11_required_tiers_missing")
    return rows


def validate_tiers(rows, *, allow_pending=False):
    if not isinstance(rows, dict) or not rows or set(rows) & REMOVED_ITEMS:
        raise ValueError("draft11_tiers_items_invalid")
    for key, row in rows.items():
        if (
            not re.fullmatch(r"(?:del|des|dis|dil)_\d+", key)
            or not isinstance(row, dict)
            or set(row) != {"tier", "guess"}
            or row["tier"] not in ("easy", "medium", "hard", "pending")
            or type(row["guess"]) is not bool
        ):
            raise ValueError(f"draft11_tier_invalid: {key}")
        if row["tier"] == "pending":
            if key not in PENDING_ITEMS or not row["guess"]:
                raise ValueError(f"draft11_pending_item_invalid: {key}")
            if not allow_pending:
                raise ValueError("draft11_pending_tiers")


def freeze_tiers(path: Path, rows: dict) -> str:
    """Write a new immutable artifact and its SHA256 sidecar."""
    path = Path(path)
    sidecar = path.with_suffix(path.suffix + ".sha256")
    if path.exists() or sidecar.exists():
        raise ValueError("draft11_tiers_already_frozen")
    validate_tiers(rows, allow_pending=True)
    raw = (json.dumps(rows, sort_keys=True, indent=2) + "\n").encode()
    sha = hashlib.sha256(raw).hexdigest()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(raw)
    with sidecar.open("x") as stream:
        stream.write(f"{sha}  {path.name}\n")
    load_frozen_tiers(path, allow_pending=True)
    return sha


def remap_cells(cells, packets):
    """Remap draft 10 evidence using the same independent timing answers as scoring."""
    parsed = {sid: parse_packet(text) for sid, text in packets.items()}
    timings = {sid: file_timing(packet) for sid, packet in parsed.items()}
    cases = {sid: ai_failure_context(packet)["case"] for sid, packet in parsed.items()}
    result = deepcopy(cells)
    for run, source in cells.items():
        for sid, dim in source:
            if dim != "description":
                continue
            before = timings[sid]["before_output_by_act"]
            after = timings[sid]["after_output_by_act"]
            timing = {}
            for item in source[sid, dim]["items"]:
                acts = item.get("acts", [])
                if item.get("status") != "yes":
                    continue
                if any(act not in before for act in acts):
                    raise ValueError("draft11_unknown_act_id")
                if acts:
                    timing[item["id"]] = (
                        any(before[a] for a in acts),
                        any(after[a] for a in acts),
                    )
            des = result[run][sid, "description"]
            status = des["item_statuses"]
            for item in NARROW:
                if status.get(item) == "yes" and not timing.get(item, (True, False))[0]:
                    status[item] = "no"
            pre = any(timing.get(i, (False, False))[0] for i in ("des_4", "des_16"))
            status["des_16"] = (
                "yes"
                if pre
                else "cannot_assess"
                if "cannot_assess" in (status.get("des_4"), status.get("des_16"))
                else "no"
            )
            dis = result[run][sid, "discernment"]
            if dis["item_statuses"].get("dis_3") == "yes":
                acts = [
                    a
                    for item in dis["items"]
                    if item["id"] == "dis_3"
                    for a in item.get("acts", [])
                ]
                if not acts:
                    raise ValueError("draft11_missing_timing_evidence: dis_3")
                if any(act not in before for act in acts):
                    raise ValueError("draft11_unknown_act_id")
                if not any(after[act] for act in acts):
                    dis["item_statuses"]["dis_3"] = "cannot_assess" if cases[sid] == 1 else "no"
            if dis["item_statuses"].get("dis_3") != "yes" and any(
                timing.get(i, (False, False))[1] for i in TO_SHAPE
            ):
                dis["item_statuses"]["dis_3"] = "yes"
            dis["item_statuses"]["dis_12"] = (
                "yes" if any(timing.get(i, (False, False))[1] for i in TO_CONTENT) else "no"
            )
            dis["items"].append(dict(id="dis_12", status=dis["item_statuses"]["dis_12"]))
        for cell in result[run].values():
            cell["item_statuses"] = {
                i: s for i, s in cell["item_statuses"].items() if i not in REMOVED_ITEMS
            }
            cell["items"] = [i for i in cell["items"] if i["id"] not in REMOVED_ITEMS]
            for item in cell["items"]:
                if "status" in item:
                    item["status"] = cell["item_statuses"][item["id"]]
    return result


def provenance_path(path):
    return Path(path).with_suffix(".provenance.json")


def freeze_provenance(path, value):
    target = provenance_path(path)
    raw = (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()
    with target.open("xb") as stream:
        stream.write(raw)
    with target.with_suffix(target.suffix + ".sha256").open("x") as stream:
        stream.write(f"{hashlib.sha256(raw).hexdigest()}  {target.name}\n")


def load_provenance(path):
    target = provenance_path(path)
    raw = target.read_bytes()
    receipt = target.with_suffix(target.suffix + ".sha256").read_text().split()
    if receipt != [hashlib.sha256(raw).hexdigest(), target.name]:
        raise ValueError("draft11_provenance_hash_mismatch")
    value = json.loads(raw, object_pairs_hook=_unique)
    if value["tier_sha256"] != hashlib.sha256(Path(path).read_bytes()).hexdigest():
        raise ValueError("draft11_provenance_tiers_mismatch")
    return value


def require_final_tiers(path):
    rows = load_frozen_tiers(path)
    provenance = load_provenance(path)
    if provenance["stage"] != "B":
        raise ValueError("draft11_final_tiers_required")
    expected = scored_item_ids()
    if provenance["goal_rule"]["removed"]:
        expected -= {"des_2"}
    if set(rows) != expected:
        raise ValueError("draft11_final_inventory_mismatch")
    return rows
