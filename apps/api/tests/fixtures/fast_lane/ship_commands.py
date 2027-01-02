"""Offline command boundary for the fast-lane ship tests; unknown calls fail closed."""
import fcntl
import json
import os
from pathlib import Path
import sys
import time

name, args = Path(sys.argv[0]).name, sys.argv[1:]
root = Path(os.environ["SHIP_FIXTURES"])
state_path = root / "state.json"
state = json.loads(state_path.read_text())
sha = state["sha"]
with (root / "calls.jsonl").open("a") as log:
    log.write(json.dumps([name, *args]) + "\n")


def emit(value):
    print(json.dumps(value))


def save():
    state_path.write_text(json.dumps(state))


def option(flag):
    return args[args.index(flag) + 1]


def log_rollout_lock(operation):
    path = root / ".cache/aiw-release/rollout.lock"
    held = False
    if path.exists():
        with path.open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                held = True
    with (root / "lock-states.jsonl").open("a") as log:
        log.write(json.dumps([operation, held]) + "\n")


def task(component, revision):
    return f"arn:aws:ecs:us-east-1:123456789012:task-definition/aiw-dedicated-{component}:{revision}"


def definition(component, revision):
    image_sha = sha if revision == 2 else "b" * 40
    return {"taskDefinitionArn": task(component, revision), "family": f"aiw-dedicated-{component}",
            "status": "ACTIVE", "containerDefinitions": [{"name": component,
            "image": f"registry/aiw-{'app' if component == 'app' else 'api'}:{image_sha}",
            "environment": [{"name": "AIW_GIT_SHA", "value": image_sha}]}]}


def aws():
    if state.get("login_fail"):
        print("authmux: offline credentials expired", file=sys.stderr)
        sys.exit(41)
    if args == ["sts", "get-caller-identity", "--output", "json"]:
        sys.exit(41 if state.get("login_fail") else 0)
    operation = args[1]
    if operation == state.get("fail"):
        sys.exit(42)
    if operation in {"describe-services", "update-service"}:
        log_rollout_lock(operation)
    if args[0] == "ecr":
        repo = option("--repository-name") if "--repository-name" in args else ""
        if operation == "get-login-password":
            print("offline-password")
        elif operation in {"describe-images", "batch-get-image"}:
            assert option("--image-ids") == f"imageTag={sha}", args
            if repo not in state["published"]:
                print("ImageNotFoundException", file=sys.stderr)
                sys.exit(1)
            if operation == "describe-images":
                emit({"imageDetails": [{"imageDigest": f"sha256:{repo}", "imageTags": [sha]}]})
            else:
                emit({"images": [{"imageId": {"imageDigest": f"sha256:{repo}"},
                                  "imageManifest": "{}"}]})
        elif operation == "describe-image-scan-findings":
            emit({"imageScanStatus": {"status": "COMPLETE"},
                  "imageScanFindings": {"findingSeverityCounts": {"HIGH": state.get("high", 0)}}})
        else:
            raise AssertionError(args)
    elif args[:2] == ["inspector2", "list-coverage"]:
        criteria = json.loads(option("--filter-criteria"))
        emit({"coveredResources": [{
            "resourceId": criteria["resourceId"][0]["value"],
            "resourceType": "AWS_ECR_CONTAINER_IMAGE", "scanType": "PACKAGE",
            "scanStatus": {"statusCode": "ACTIVE", "reason": "SUCCESSFUL"},
            "lastScannedAt": "2026-11-10T22:16:25Z",
        }]})
    elif args[:2] == ["inspector2", "list-findings"]:
        emit({"findings": []})
    elif args[:2] == ["ecs", "describe-services"]:
        services = args[args.index("--services") + 1:args.index("--output")]
        result = []
        for service in services:
            component = service.removeprefix("aiw-dedicated-")
            revision = state["live"][component]
            arn = task(component, revision)
            result.append({"serviceName": service, "taskDefinition": arn, "desiredCount": 1,
                           "runningCount": 1, "pendingCount": 0, "deployments": [{"id": service,
                           "status": "PRIMARY", "taskDefinition": arn, "failedTasks": state.get("failed_tasks", 0),
                           "rolloutState": state.get("rollout_state", "COMPLETED"),
                           "desiredCount": 1, "runningCount": 1}]})
        emit({"failures": [], "services": result})
    elif args[:2] == ["ecs", "describe-task-definition"]:
        arn = option("--task-definition")
        component, revision = arn.rsplit("-", 1)[1].split(":")
        if int(revision) == 2 and component not in state["registered"]:
            sys.exit(1)
        live = definition(component, int(revision))
        # ECS adds defaults and returns tags outside taskDefinition.
        live["containerDefinitions"][0]["cpu"] = 0
        emit({"taskDefinition": live})
    elif args[:2] == ["ecs", "register-task-definition"]:
        component = Path(option("--cli-input-json")).stem
        state["registered"].append(component)
        save()
        emit({"taskDefinition": definition(component, 2)})
        if state.get("drift_after_register"):
            state["live"]["api"] = 9
            save()
    elif args[:2] == ["ecs", "update-service"]:
        component = option("--service").removeprefix("aiw-dedicated-")
        state["live"][component] = int(option("--task-definition").rsplit(":", 1)[1])
        save()
        emit({})
    else:
        raise AssertionError(args)


if name == "authmux":
    assert args[:3] == ["exec", "--", "aws"], args
    args = args[3:]
    aws()
elif name == "aws":
    raise AssertionError("AWS must go through authmux")
elif name == "git":
    if args[-2:] == ["rev-parse", "--show-toplevel"]:
        print(os.environ["SHIP_ROOT"])
    elif args == ["rev-parse", "HEAD"]:
        print(sha)
    elif args[:2] in (["status", "--porcelain"], ["tag", "--points-at"]):
        pass
    elif args[:2] == ["merge-base", "--is-ancestor"]:
        sys.exit(0)
    elif args[:2] == ["diff", "--name-only"]:
        assert args[2:4] == ["b" * 40, sha], args
        prefixes = args[args.index("--") + 1:]
        print("\n".join(path for path in state.get("schema_paths", [])
                        if any(path == prefix or path.startswith(prefix + "/") for prefix in prefixes)))
    else:
        raise AssertionError(args)
elif name in {"uv", "python"}:
    if "deploy/aws/release_gate_timeout.py" in args:
        os.execv(sys.executable, [sys.executable, *args[args.index("deploy/aws/release_gate_timeout.py"):]])
    elif any("release_gate_sha.py" in arg for arg in args):
        emit({"gate_sha": "c" * 40, "reason": "metadata merge"})
    elif any("plan_aws_release_components.py" in arg for arg in args):
        emit({"deploy_api_worker": True, "deploy_app": True, "roll_app_after_api": True,
              "deployed_api_sha": "b" * 40, "deployed_app_sha": "b" * 40, "reasons": []})
    elif any("derive_aws_service_release_env.py" in arg for arg in args):
        Path(option("--output")).write_text("offline\n")
    elif any("render_aws_deploy_templates.py" in arg for arg in args):
        output = Path(option("--output-dir")) / "ecs/task-definitions"
        output.mkdir(parents=True)
        for component in ("api", "worker", "app"):
            rendered = definition(component, 2)
            del rendered["taskDefinitionArn"], rendered["status"]
            rendered["tags"] = [{"key": "project", "value": "aiw"}]
            if component == "api":
                for key in ("AIW_STUDY_ENTRY_RUN_ID", "AIW_STUDY_ENTRY_TENANT_ID", "AIW_STUDY_SCORING_UNIT_SHA256"):
                    rendered["containerDefinitions"][0]["environment"].append({"name": key, "value": os.environ[key]})
                rendered["containerDefinitions"][0]["environment"].append(
                    {"name": "AIW_SSO_ENABLED", "value": os.environ.get("AIW_SSO_ENABLED") or "false"})
            (output / f"{component}.json").write_text(json.dumps(rendered))
    else:
        raise AssertionError(args)
elif name == "gh":
    assert args == ["run", "list", "--commit", "c" * 40, "--workflow", args[5],
                    "--event", "push", "--json", "conclusion,status"]
    state["gate_reads"] = state.get("gate_reads", 0) + 1
    save()
    pending = state.get("gate_pending") or state["gate_reads"] <= state.get("gate_pending_reads", 0)
    if not pending:
        time.sleep(state.get("gate_delay", 0))
        if state.get("expire_after_gate") and args[5] == "secret-scan.yml":
            state["login_fail"] = True
            save()
    emit([{"status": "in_progress" if pending else "completed",
           "conclusion": None if pending else "success"}])
elif name == "docker":
    operation = args[0]
    if operation == state.get("fail"):
        sys.exit(42)
    if args[:2] == ["buildx", "build"]:
        # Builds run concurrently; each writes its own image receipt.
        (root / option("--tag").split(":")[0]).touch()
    elif args[:2] == ["image", "inspect"]:
        image = args[-1]
        if "/" not in image and not (root / image.split(":")[0]).exists():
            sys.exit(1)
        print(f"git-{sha}" if "version" in option("--format") else sha)
    elif operation == "push":
        state["published"].append(args[1].rsplit("/", 1)[1].split(":")[0])
        save()
    elif operation == "login":
        # Match --password-stdin: drain the producer before closing the pipe.
        sys.stdin.buffer.read()
    elif operation not in {"tag", "pull"}:
        raise AssertionError(args)
elif name == "curl":
    if args[-1] == "https://ship-api.example.test/v1/meta/version":
        emit({"git_sha": sha})
    else:
        assert args[-1] == "https://ship-app.example.test/", args
        print("200")
else:
    raise AssertionError((name, args))
