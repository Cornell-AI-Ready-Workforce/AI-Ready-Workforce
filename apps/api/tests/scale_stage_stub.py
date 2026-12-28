"""Exercise the release wrapper, including the migrations task used by scale-rest."""

import sys

STUBS = r'''
authmux() {
  case "$*" in
    "exec -- aws "*) export CONTEXT=default; shift 3 ;;
    "exec --context aiw-admin -- aws "*) export CONTEXT=admin; shift 5 ;;
    *) return 98 ;;
  esac
  "$FIXTURES/aws" "$@"
}
sleep() { SECONDS=$((SECONDS + 1000)); }
uv() { printf '{"gate_sha":"%s","reason":"fixture"}\n' "$SHA"; }
gh() { echo '[{"status":"completed","conclusion":"success"}]'; }
'''

AWS = r'''
import json
import os
from pathlib import Path
import sys

root = Path(os.environ["FIXTURES"])
scenario = os.environ["SCENARIO"]
args = sys.argv[1:]
autoscaled = scenario.startswith("autoscaled")
all_services = ["aiw-dedicated-" + name for name in ("worker", "api", "app")]
single = "aiw-dedicated-" + os.environ["STAGE_NAME"].partition("-")[2].split("-")[0]


def value(flag):
    return args[args.index(flag) + 1]


def log(line):
    with (root / "actions").open("a") as stream:
        print(line, file=stream)


match args[:2]:
    case ["sts", "get-caller-identity"]:
        account = os.environ["AIW_AWS_ACCOUNT_ID"]
        context = os.environ["CONTEXT"]
        if scenario == "wrong-" + context:
            account = account[::-1]
        output = value("--output") if "--output" in args else os.environ.get("AWS_DEFAULT_OUTPUT", "json")
        if output == "text":
            print(account)
            sys.exit(0)
        print(json.dumps({} if scenario == "missing-" + context else {"Account": account}))
    case ["rds", "describe-db-instances"]:
        assert value("--db-instance-identifier") == "aiw-staging-postgres"
        log("budget")
        if scenario == "lookup-failed":
            sys.exit(254)
        if scenario == "unknown":
            print("db.unknown")
            sys.exit(0)
        print("db.t4g.medium" if scenario == "budget" else "db.t4g.large")
    case ["ecs", "describe-task-definition"]:
        print('{"taskDefinition":{"containerDefinitions":[{"name":"migrations"}]}}')
    case ["ecs", "register-task-definition"]:
        print('{"taskDefinition":{"taskDefinitionArn":"arn:test"}}')
    case ["ecs", "run-task"]:
        if scenario == "not-started":
            log("not-started")
            sys.exit(254)
        command = json.loads(value("--overrides"))["containerOverrides"][0]["command"]
        assert command == ["python", "apps/api/scripts/apply_schema_one_shot.py", "open-work-read.sql"]
        print('{"tasks":[{"taskArn":"arn:task"}]}')
    case ["ecs", "wait"] if args[2] == "tasks-stopped":
        pass
    case ["ecs", "describe-tasks"]:
        log("open-work")
        (root / "checked").touch()
        container = {"name": "migrations", "exitCode": int(scenario == "busy")}
        print(json.dumps({"tasks": [{"lastStatus": "STOPPED", "containers": [container]}]}))
    case ["application-autoscaling", "describe-scalable-targets"]:
        if scenario == "limits-unreadable":
            sys.exit(254)
        if scenario == "limits-malformed":
            print('{"Unexpected": []}')
            sys.exit(0)
        ids = args[args.index("--resource-ids") + 1:args.index("--output")]
        assert all(name.startswith("service/aiw-staging/aiw-dedicated-") for name in ids)
        print(json.dumps({"ScalableTargets": [{"ResourceId": name} for name in ids] if autoscaled else []}))
    case ["application-autoscaling", "register-scalable-target"]:
        assert autoscaled
        name = value("--resource-id").rsplit("/", 1)[1]
        low, high = int(value("--min-capacity")), int(value("--max-capacity"))
        log(f"{name} limits {low}-{high}")
        if scenario != "autoscaled-stuck":
            (root / name).write_text(str(max(low, min(high, 4 if scenario == "autoscaled-busy" else 1))))
    case ["ecs", "update-service"]:
        service = value("--service")
        count = value("--desired-count")
        log(f"{service} {count}")
        if scenario == "update-failed" and service == "aiw-dedicated-api":
            sys.exit(254)
        (root / service).write_text(count)
    case ["ecs", "wait"] if args[2] == "services-stable":
        services = args[args.index("--services") + 1:]
        assert services == all_services or services == [single]
        log("wait")
        (root / "waited").touch()
        if scenario == "remote-roll":
            (root / "rolled").touch()
        sys.exit(42 if scenario == "unstable" else 0)
    case ["ecs", "describe-services"]:
        names = args[args.index("--services") + 1:args.index("--output")]
        assert names == all_services or (len(names) == 1 and names[0] in all_services)
        log("counts" if (root / names[0]).exists() else "stability")
        services = []
        for name in names:
            path = root / name
            count = int(path.read_text()) if path.exists() else (4 if scenario == "autoscaled-busy" else 1)
            services.append({"serviceName": path.name, "desiredCount": count,
                             "pendingCount": 0, "runningCount": count, "deployments": [{"status": "PRIMARY"}],
                             "taskDefinition": "arn:2" if (root / "rolled").exists() else "arn:1"})
        if scenario == "no-revision" or (scenario == "revision-lost" and (root / "waited").exists()):
            del services[-1]["taskDefinition"]
        if scenario == "rolling" or (scenario.endswith("late-roll") and (root / "checked").exists()):
            services[-1]["deployments"].append({"status": "ACTIVE"})
        if scenario == "autoscaled-worker-wait":
            if names == [all_services[0]] and (root / names[0]).exists():
                (root / "rolling-api").touch()
            if (root / "rolling-api").exists() and all_services[1] in names:
                services[names.index(all_services[1])]["deployments"].append({"status": "ACTIVE"})
        if scenario == "pending":
            services[1]["pendingCount"] = 1
        if scenario == "short":
            services[0]["runningCount"] = 0
        print(json.dumps({"services": services, "failures": []}))
    case _:
        sys.exit(f"unexpected command {args}")
'''


def run_scale(run_lane, tmp_path, stage, scenario, *, require_actions=True):
    aws = tmp_path / "aws"
    aws.write_text(f"#!/bin/sh\nexec \"$TEST_PYTHON\" - \"$@\" <<'PYTHON'\n{AWS}\nPYTHON\n")
    aws.chmod(0o755)
    result = run_lane(tmp_path, stage, STUBS, {
        "TEST_PYTHON": sys.executable,
        "SCENARIO": scenario,
        "STAGE_NAME": stage,
        "AIW_PRIVATE_SUBNET_ID_1": "subnet-1",
        "AIW_PRIVATE_SUBNET_ID_2": "subnet-2",
        "AIW_API_SECURITY_GROUP_ID": "sg-test",
    })
    actions = tmp_path / "actions"
    assert actions.exists() or not require_actions, result.stdout + result.stderr
    return result, actions.read_text().splitlines() if actions.exists() else []
