from types import SimpleNamespace

import pytest

from app.services.scenarios import _scenario

DIMENSIONS = ["delegation", "adaptive_flexibility"]


def _content(protocol, task_count):
    attempt = SimpleNamespace(key="task_1", company="Acme", rubric_id=None)
    family = SimpleNamespace(id="family-1", rubric_id="rubric-1", status="published", template_lifecycle_status="active",
                             governance_policy={"duration_minutes": 30},
                             flow_config=SimpleNamespace(attempts=[attempt] * task_count, scoring_protocol=protocol))
    rubric = {"dimensions": [{"key": key} for key in DIMENSIONS]}
    return SimpleNamespace(family=family, rubrics={"rubric-1": rubric}, case=SimpleNamespace(title="Case"))


@pytest.mark.parametrize(("protocol", "label_only"), [(None, False), ("steps_v1", True)])
@pytest.mark.parametrize('task_count', [1, 2])
def test_adaptive_flexibility_is_label_only_where_it_has_no_score(protocol, label_only, task_count):
    scenario = _scenario(_content(protocol, task_count), None)
    for task in scenario.tasks:
        assert task.label_only_dimensions == (["adaptive_flexibility"] if label_only and task_count == 2 else [])
        assert task.dimensions == (["delegation"] if label_only or task_count == 1 else DIMENSIONS)
