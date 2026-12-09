import json
import os
import subprocess
import sys

import pytest

from deploy_test_env import fake_deploy_values as fake_deploy_values, use_empty_fast_lane_env
from test_aws_service_release_env import (
    ACCOUNT_ID, REGION, ROOT, _primary_container, _task_definition_files, _task_document, _write_task_document,
)

pytestmark = pytest.mark.usefixtures("fake_deploy_values")


@pytest.mark.parametrize(("deviation_service", "action"), [
    ("api", "carry"), ("api", "drop"), ("worker", "drop"), ("app", "drop"),
])
def test_fast_lane_renders_and_plans_declared_environment_deviations(tmp_path, monkeypatch, action, deviation_service):
    use_empty_fast_lane_env(monkeypatch, tmp_path)
    paths = _task_definition_files(tmp_path)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    name = "AIW_DATABASE_STATEMENT_TIMEOUT_MS"
    value = "180000" if deviation_service == "worker" else '  "literal"\n${AIW_GIT_SHA}\\value  '
    for service, path in paths.items():
        document = _task_document(path)
        container = _primary_container(document, service)
        repository = "aiw-app" if service == "app" else "aiw-api"
        container["image"] = f"{ACCOUNT_ID}.dkr.ecr.{REGION}.amazonaws.com/{repository}:{sha}"
        next(item for item in container["environment"] if item["name"] == "AIW_GIT_SHA")["value"] = sha
        if service == deviation_service:
            container["environment"].append({"name": name, "value": value})
        _write_task_document(path, document)
    deviations = tmp_path / "approved deviations.json"
    deviations.write_text(json.dumps([{"service": deviation_service, "name": name, "action": action}]))
    services = {"failures": [], "services": [
        {"serviceName": f"aiw-dedicated-{service}", "taskDefinition": service}
        for service in paths
    ]}
    (tmp_path / "services.json").write_text(json.dumps(services))
    bash_env = tmp_path / "bash-env"
    # Run the real deriver, renderer, and planner against stubbed AWS reads.
    bash_env.write_text((ROOT / "apps/api/tests/fixtures/fast_lane/render_reads.sh").read_text() + '''
gh() { echo "unexpected gh: $*" >&2; return 99; }
''')
    for path in paths.values():
        path.write_text(path.read_text().replace("mail.aiw.test", "mail.fixture.test"))
    work = tmp_path / "work"
    env = {
        **os.environ, "BASH_ENV": str(bash_env), "FIXTURES": str(tmp_path),
        "AIW_AWS_ACCOUNT_ID": ACCOUNT_ID, "AIW_SES_IDENTITY_DOMAIN": "mail.fixture.test",
        "TEST_PYTHON": sys.executable, "AIW_FAST_LANE_CAFFEINATED": "1",
        "AIW_FAST_LANE_WORK": str(work), "AIW_FAST_LANE_ENV_DEVIATIONS": str(deviations),
    }
    originals = {service: path.read_bytes() for service, path in paths.items()}
    for stage in ("render", "plan", "plan"):
        result = subprocess.run(
            ["bash", str(ROOT / "deploy/aws/release_fast_lane.sh"), stage, sha],
            env=env, capture_output=True, text=True, timeout=20,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    for service, path in paths.items():
        assert path.read_bytes() == originals[service]
        assert (work / f"prior-{service}-task-definition.json").read_bytes() == originals[service]
        task = json.loads((work / f"rendered/ecs/task-definitions/{service}.json").read_text())
        environment = {entry["name"]: entry["value"] for entry in task["containerDefinitions"][0]["environment"]}
        if service == deviation_service and action == "carry":
            assert environment[name] == value
        else:
            assert name not in environment
    plan = (work / "plan.tsv").read_text()
    assert plan.count(f"env-deviation\t{deviation_service}\t{action}\t{name}\n") == 1
    assert value not in plan
    if action == "drop":
        assert f"aiw-dedicated-{deviation_service}\troll\t{sha}\n" in plan
        unit = "deploy_app" if deviation_service == "app" else "deploy_api_worker"
        assert json.loads((work / "plan.json").read_text())[unit] is True
    env.pop("AIW_FAST_LANE_ENV_DEVIATIONS")
    result = subprocess.run(
        ["bash", str(ROOT / "deploy/aws/release_fast_lane.sh"), "render", sha],
        env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 1
    assert f"{deviation_service} environment contains unexpected {name}" in result.stderr
    assert "AIW_FAST_LANE_ENV_DEVIATIONS" in result.stderr
    assert not (work / "plan.tsv").exists()
    assert not (work / "env-deviations.tsv").exists()
    assert not (work / "rendered").exists()
    for stage in ("plan", "register"):
        result = subprocess.run(
            ["bash", str(ROOT / "deploy/aws/release_fast_lane.sh"), stage, sha],
            env=env, capture_output=True, text=True, timeout=20,
        )
        assert result.returncode == 1
        assert "run render" in result.stderr
