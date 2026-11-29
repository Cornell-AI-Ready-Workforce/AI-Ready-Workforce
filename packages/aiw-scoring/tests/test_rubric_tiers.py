"""Ordered tier calibration, historical remaps, receipts and launch outcomes."""

import pytest
from tier_corpus import outcome

from aiw_scoring import draft11_tiers as legacy
from aiw_scoring import tiers
from aiw_scoring.rubric import load_rubric


@pytest.fixture(scope="module")
def spec():
    return load_rubric()


@pytest.mark.parametrize(
    "mutation",
    [
        None,
        "empty",
        "retired",
        "name",
        "named_item",
        "guess",
        "pending_guess",
        "pending_forbidden",
        "allowed_pending",
    ],
)
def test_tier_validation_matches_legacy_refusals(spec, mutation):
    rows = {key: dict(value) for key, value in spec.tiers.items()}
    allow = mutation == "allowed_pending"
    if mutation == "empty":
        rows = {}
    elif mutation == "retired":
        rows["des_4"] = dict(tier="easy", guess=False)
    elif mutation == "name":
        rows["zzz_extra"] = dict(tier="easy", guess=False)
    elif mutation == "named_item":
        # A <dim>_<name> id is a derivation item id only (L537); a schema 1 rubric refuses it.
        rows["dil_vendor_check"] = dict(tier="easy", guess=False)
    elif mutation == "guess":
        rows["des_6"]["guess"] = "no"
    elif mutation in ("pending_guess", "pending_forbidden", "allowed_pending"):
        rows["des_6"] = dict(tier="pending", guess=mutation != "pending_guess")
    assert outcome(lambda: tiers.validate_tiers(spec, rows, allow_pending=allow)) == outcome(
        lambda: legacy.validate_tiers(rows, allow_pending=allow)
    )


@pytest.mark.parametrize(
    "shares,overrides",
    [
        ({"des_3": -0.1}, None),
        ({"des_3": 1.1}, None),
        ({"des_3": True}, None),
        ({"des_3": float("nan")}, None),
        ({"des_3": 0.5}, {"des_3": "unknown"}),
        ({"unknown": 0.5}, None),
        ({}, {"unknown": "hard"}),
        ({"des_3": 0.15}, {"des_3": "hard"}),
    ],
)
def test_share_values_and_overrides_match_legacy(spec, shares, overrides):
    from aiw_scoring.tier_levels import tiers_from_shares

    start = {key: dict(value) for key, value in spec.tiers.items()}
    assert outcome(
        lambda: tiers.tiers_from_shares(spec, shares, overrides, starting=start)
    ) == outcome(lambda: tiers_from_shares(shares, overrides, starting_tiers=start))
