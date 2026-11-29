"""Profile selection moves contract text without changing any of its bytes."""

import pytest
import yaml

from app.services.assistant import POLICY_PATH
from app.services.assistant_html_contracts import _contracts, render_html_contracts


PARTS = yaml.safe_load(POLICY_PATH.read_text())["output_contract"]


@pytest.mark.parametrize("profiles", [
    ["deck"], ["document", "deck"], ["email", "document", "deck"],
    ["document"], ["email"], ["document", "email"],
])
def test_output_contract_selects_only_the_deck_layout_lines(profiles):
    rendered = render_html_contracts({"deliverable_slots": [
        {"content_mode": "output_html_v1", "profile": profile} for profile in profiles
    ]})
    assert len(rendered) == 1
    contract = rendered[0]
    keys = ("before_deck_layout", "deck_layout", "after_deck_layout") if "deck" in profiles else (
        "before_deck_layout", "after_deck_layout")
    assert contract == "\n".join(PARTS[key] for key in keys)
    layout = PARTS["deck_layout"].splitlines()
    assert len(layout) == 7
    assert all(line.startswith("  ") for line in layout)
    assert sum(line.startswith("  ") for line in contract.splitlines()) == (7 if "deck" in profiles else 0)
    assert sum(line.startswith("- deck:") for line in contract.splitlines()) == 1
    lines = contract.splitlines()
    inline = lines[next(index for index, line in enumerate(lines) if line.startswith("Text elements (")) + 1]
    assert inline in PARTS["after_deck_layout"].splitlines()
    assert inline not in PARTS["deck_layout"].splitlines()


@pytest.mark.parametrize(("visible", "keys"), [
    ({}, []),
    ({"artifacts": [{"content_mode": "output_html_v1"}]}, []),
    ({"deliverable_slots": [{"content_mode": "text"}]}, []),
    ({"deliverable_slots": [{"content_mode": "deck_html_v1"}]}, ["deck_contract"]),
    ({"artifacts": [{"content_mode": "source_html_v1"}]}, ["source_contract"]),
    ({"deliverable_slots": [{"content_mode": "deck_html_v1"}],
      "artifacts": [{"content_mode": "source_html_v1"}]}, ["deck_contract", "source_contract"]),
])
def test_without_an_output_slot_the_existing_contracts_do_not_change(visible, keys):
    assert render_html_contracts(visible) == [_contracts()[key] for key in keys]


def test_only_an_output_deck_profile_enables_the_output_deck_layout():
    blocks = render_html_contracts({"deliverable_slots": [
        {"content_mode": "deck_html_v1"}, {"content_mode": "output_html_v1", "profile": "document"},
    ], "artifacts": [{"content_mode": "output_html_v1", "profile": "deck"}]})
    assert blocks[0] == _contracts()["deck_contract"]
    assert blocks[1] == "\n".join(PARTS[key] for key in ("before_deck_layout", "after_deck_layout"))
