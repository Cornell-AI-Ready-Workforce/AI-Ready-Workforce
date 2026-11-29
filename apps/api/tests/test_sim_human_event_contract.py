from __future__ import annotations

from pathlib import Path


def test_supervised_simulation_cannot_bypass_real_product_event_owners() -> None:
    sim_root = Path(__file__).parents[1] / "app" / "sim"
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted(sim_root.glob("*.py"))
    )

    assert "append_test_scoring_events" not in source
    assert "session_repository.append_events" not in source
    assert "/events" not in source
