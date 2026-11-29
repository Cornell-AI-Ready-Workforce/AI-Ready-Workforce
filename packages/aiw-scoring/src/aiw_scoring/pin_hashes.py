"""Verify declared package pins against the current content hashes."""

# Keep stored production units valid for bytes removed from the public tree.
# Only those units' pinned paths belong here. A new entry needs an owner decision (L720).
_REDACTED_PINS = {
    "src/aiw_research/schemas/rubrics/study1-draft11.json": (
        "d127c74b429e9c5c58cf29c1ef00bdea25cc29bacde520b8dd7dd94b585f7f2f",
        "9cbe4b63700ca0b8e85086f75c8b3d8c7d6723e50cabfe996cacd595724ffd1f",
    ),
    "src/aiw_research/schemas/rubrics/study1-draft11-l630.json": (
        "fd90121c9736951c589d02adbe9b7b1685fd05fb22b8c768f5489818bebefeb0",
        "2bd7f3454ebefc9f300b3117586c23836cb8dc2933257f658a9c009d632e899b",
    ),
    "src/aiw_research/schemas/steps_v6/description-d13.derive.txt": (
        "c07682ae768f54dd0dbb9265f6c477a9f250bc63d9e4278389bf59b5f72dc171",
        "c6811eba4356393b4862ef5d031e10c1f4b013008e2ef262768c1ceb11103d58",
    ),
}


def pin_hash_matches(path: str, declared: str, current: str, *, block: str) -> bool:
    return declared == current or (
        block == "document" and _REDACTED_PINS.get(path) == (declared, current)
    )
