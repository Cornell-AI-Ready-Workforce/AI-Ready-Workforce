"""Flow config validation of the coaching topics, sources and checks that coaching context and the action ledger read."""
import pytest

from app.schemas.task_families import TaskFamilyFlowConfig


@pytest.mark.parametrize(("topic", "path"), [
    ("unknown topic", "People and availability.xlsx"),
    ("attendee count", "   "),
])
def test_flow_config_rejects_invalid_coaching_source(topic, path):
    with pytest.raises(ValueError, match=topic):
        TaskFamilyFlowConfig(
            coaching_topics=["attendee count"], coaching_sources={topic: path},
        )


@pytest.mark.parametrize("topic,index", [
    ("unknown topic", 1), ("room capacity", 0),
    ("room capacity", True), ("room capacity", "1"),
])
def test_flow_config_rejects_invalid_coaching_checks(topic, index):
    with pytest.raises(ValueError):
        TaskFamilyFlowConfig(coaching_topics=["room capacity"], coaching_checks={topic: index})
