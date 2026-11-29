"""A test family that publishes, activates, is assigned or launches carries a scoring unit, as production ones do.

Tests whose subject is not the unit give a stored family the unit of its own materials with
family_unit.attach_unit: no API gives a case-generated, directly stored or manifest-imported family a unit.
publish_bound attaches the unit and then publishes. bound_flow_config puts a manifest or a stored family on
steps_v1 with the shipped study1 binding until attach_unit replaces the binding. The example folders carry
their own unit, which a bundle import stores.

STUDY1_BINDING is the package binding. It scores only sessions frozen without a unit, which a test stores
directly to cover that path.
"""

from typing import Any
from uuid import UUID

from aiw_scoring.binding_resolution import shipped_pins
from family_unit import attach_unit

STUDY1_BINDING = shipped_pins("study1")


def bound_flow_config(flow_config: dict[str, Any]) -> dict[str, Any]:
    """A manifest or request flow config on steps_v1 and the study1 binding."""
    return {**flow_config, "scoring_protocol": "steps_v1", "scoring_binding": dict(STUDY1_BINDING)}


def publish_bound(client: Any, task_family_id: UUID | str, **kwargs: Any) -> Any:
    """Give a stored family the unit of its own materials, then publish it through the API."""
    attach_unit(task_family_id)
    return client.post(f"/v1/task-families/{task_family_id}/publish", **kwargs)
