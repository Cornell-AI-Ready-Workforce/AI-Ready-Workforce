"""Offline CLI responses for the two release scan entry points."""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys

import yaml


ROOT = Path(__file__).resolve().parents[3]
DIGEST = "sha256:" + "a" * 64
RESOURCE = f"arn:aws:ecr:us-east-1:123456789012:repository/aiw-api/{DIGEST}"
SCAN_CASES = [
    ("delayed-ecr", "ECR delayed HIGH", 1),
    ("delayed-inspector", "Inspector delayed HIGH", 1),
    ("clean-settled", None, 0),
    ("on-push-clean", None, 0),
    ("on-push-high", "Inspector HIGH title", 0),
    ("on-push-unscanned", "findings did not settle within 49 attempts", 48),
    ("shared-titles", "Shared HIGH title", 0),
    ("never-settles", "findings did not settle within 49 attempts", 48),
    ("fresh-delayed-high", "Inspector delayed HIGH", 1),
    ("fresh-clean", None, 8),
    ("fresh-negative-offset", None, 8),
    ("fresh-positive-offset", None, 8),
    ("fresh-clock-skew", None, 9),
    ("old-clean-utc-offset", None, 0),
    ("final-ecr-critical", "CRITICAL", 0),
    ("timestamp-invalid", "invalid Inspector lastScannedAt", 0),
    ("timestamp-future", "future beyond allowed clock skew", 0),
    ("timestamp-invalid-date", "invalid Inspector lastScannedAt", 0),
    ("late-clean", None, 48),
    ("coverage-missing-key", "invalid Inspector coverage response", 0),
    ("coverage-ambiguous", "ambiguous Inspector coverage", 0),
    ("coverage-null-reason", "Inspector coverage returned unknown state", 0),
    ("pending-clean", None, 1),
    ("scan-not-found", None, 1),
    ("ecr-high", "ECR HIGH title", 0),
    ("ecr-critical", "ECR CRITICAL title", 0),
    ("ecr-basic", "ECR basic HIGH title", 0),
    ("ecr-counts", "Inspector HIGH title", 0),
    ("inspector-high", "Inspector HIGH title", 0),
    ("inspector-critical", "Inspector CRITICAL title", 0),
    ("coverage-inactive", "Inspector coverage failed", 0),
    ("coverage-inactive-pending", "Inspector coverage failed", 0),
    ("coverage-inactive-progress", "Inspector coverage failed", 0),
    ("coverage-unknown", "Inspector coverage returned unknown state", 0),
    ("coverage-access-denied", "AccessDeniedException", 0),
    ("findings-access-denied", "AccessDeniedException", 0),
    ("malformed-findings", "invalid Inspector findings", 0),
    ("unknown", "unknown state", 0),
    *[(status, "terminal state", 0) for status in (
        "FAILED", "UNSUPPORTED_IMAGE", "SCAN_ELIGIBILITY_EXPIRED", "FINDINGS_UNAVAILABLE",
        "LIMIT_EXCEEDED", "IMAGE_ARCHIVED",
    )],
]


def run_scan_gate(tmp_path, lane, scenario, error, polls):
    now = datetime(2026, 11, 11, 0, 30, tzinfo=timezone.utc)
    (tmp_path / "clock").write_text(str(int(now.timestamp())))
    ecr = {"imageScanStatus": {"status": "COMPLETE"}}
    coverage = {"coveredResources": [{
        "resourceId": RESOURCE, "resourceType": "AWS_ECR_CONTAINER_IMAGE", "scanType": "PACKAGE",
        "accountId": "123456789012", "lastScannedAt": "2026-11-10T22:16:25Z",
        "scanStatus": {"statusCode": "ACTIVE", "reason": "SUCCESSFUL"},
    }]}
    findings = {"findings": []}
    first = None
    if scenario.startswith("fresh-"):
        stamp = now + timedelta(seconds=5 if scenario == "fresh-clock-skew" else 0)
        if scenario in {"fresh-negative-offset", "fresh-positive-offset"}:
            offset = timedelta(hours=-5) if scenario == "fresh-negative-offset" else timedelta(hours=5, minutes=30)
            stamp = stamp.astimezone(timezone(offset))
        coverage["coveredResources"][0]["lastScannedAt"] = stamp.isoformat().replace("+00:00", "Z")
        if scenario == "fresh-delayed-high":
            first = {"ecr": ecr, "coverage": coverage, "findings": findings}
            findings = {"findings": [{"severity": "HIGH", "status": "ACTIVE", "title": "Inspector delayed HIGH"}]}
    if scenario == "old-clean-utc-offset":
        coverage["coveredResources"][0]["lastScannedAt"] = (now - timedelta(minutes=5)).isoformat(timespec="microseconds")
    if scenario.startswith("timestamp-"):
        coverage["coveredResources"][0]["lastScannedAt"] = {
            "timestamp-invalid": "not-a-time",
            "timestamp-future": (now + timedelta(seconds=6)).isoformat(),
            "timestamp-invalid-date": "2026-02-30T00:00:00Z",
        }[scenario]
    if scenario.startswith("on-push-"):
        coverage["coveredResources"][0].update({
            "scanStatus": {"statusCode": "INACTIVE", "reason": "SCAN_FREQUENCY_SCAN_ON_PUSH"},
            "lastScannedAt": "2026-11-10T19:22:13.918000-05:00",
        })
        if scenario == "on-push-unscanned":
            coverage["coveredResources"][0].pop("lastScannedAt")
        elif scenario == "on-push-high":
            findings = {"findings": [{"severity": "HIGH", "status": "ACTIVE", "title": "Inspector HIGH title"}]}
    if scenario == "shared-titles":
        ecr["imageScanFindings"] = {"findingSeverityCounts": {"HIGH": 2}, "enhancedFindings": [
            {"severity": "HIGH", "title": "Shared HIGH title"},
            {"severity": "HIGH", "title": "ECR only HIGH title"},
        ]}
        findings = {"findings": [
            {"severity": "HIGH", "status": "ACTIVE", "title": title}
            for title in ("Shared HIGH title", "Shared HIGH title", "Inspector only HIGH title")
        ]}
    if scenario in {"delayed-ecr", "delayed-inspector", "pending-clean", "scan-not-found"}:
        first = {"ecr": {"imageScanStatus": {"status": "COMPLETE"}},
                 "coverage": {"coveredResources": []}, "findings": findings}
        if scenario == "pending-clean":
            first["ecr"] = {"imageScanStatus": {"status": "PENDING"}}
            ecr = {"imageScanStatus": {"status": "ACTIVE"}}
        elif scenario == "scan-not-found":
            first["ecr"] = {"error": "ScanNotFoundException"}
    if scenario == "never-settles":
        # ACTIVE alone cannot prove that the initial scan has finished.
        coverage["coveredResources"][0].pop("lastScannedAt")
    if scenario.startswith("ecr-") or scenario == "delayed-ecr":
        severity = "CRITICAL" if scenario == "ecr-critical" else "HIGH"
        title = "ECR delayed HIGH" if scenario == "delayed-ecr" else f"ECR {severity} title"
        ecr["imageScanFindings"] = {
            "findingSeverityCounts": {severity: 1},
            "enhancedFindings": [{"severity": severity, "title": title}],
        }
        if scenario == "ecr-basic":
            ecr["imageScanFindings"] = {"findings": [{"severity": "HIGH", "name": "ECR basic HIGH title"}]}
        elif scenario == "ecr-counts":
            ecr["imageScanFindings"].pop("enhancedFindings")
            findings = {"findings": [{"severity": "HIGH", "status": "ACTIVE", "title": "Inspector HIGH title"}]}
    if scenario.startswith("inspector-") or scenario == "delayed-inspector":
        severity = "CRITICAL" if scenario == "inspector-critical" else "HIGH"
        title = "Inspector delayed HIGH" if scenario == "delayed-inspector" else f"Inspector {severity} title"
        findings = {"findings": [{"severity": severity, "status": "ACTIVE", "title": title}]}
    if scenario in {"coverage-inactive", "coverage-inactive-pending", "coverage-inactive-progress", "coverage-unknown"}:
        coverage["coveredResources"][0]["scanStatus"] = {
            "statusCode": "INACTIVE" if scenario.startswith("coverage-inactive") else "NEW_STATE",
            "reason": "UNSUPPORTED_MEDIA_TYPE",
        }
        if scenario in {"coverage-inactive-pending", "coverage-inactive-progress"}:
            coverage["coveredResources"][0]["scanStatus"]["reason"] = (
                "PENDING_INITIAL_SCAN" if scenario.endswith("pending") else "SCAN_IN_PROGRESS"
            )
    if scenario == "coverage-access-denied":
        coverage = {"error": "AccessDeniedException"}
    if scenario == "coverage-missing-key":
        coverage = {}
    if scenario == "coverage-ambiguous":
        coverage["coveredResources"] *= 2
    if scenario == "coverage-null-reason":
        coverage["coveredResources"][0]["scanStatus"]["reason"] = None
    if scenario == "findings-access-denied":
        findings = {"error": "AccessDeniedException"}
    if scenario == "malformed-findings":
        findings = {}
    if scenario == "unknown" or scenario.isupper():
        ecr = {"imageScanStatus": {"status": "NEW_STATE" if scenario == "unknown" else scenario}}
    rounds = ([first] if first else []) + [{"ecr": ecr, "coverage": coverage, "findings": findings}]
    if scenario == "late-clean":
        coverage["coveredResources"][0]["lastScannedAt"] = (now + timedelta(seconds=590)).isoformat()
        pending = {"ecr": {"imageScanStatus": {"status": "PENDING"}}}
        rounds = [pending] * 39 + rounds
    (tmp_path / "responses.json").write_text(json.dumps(rounds))
    stub = tmp_path / "aws_stub.py"
    stub.write_text(r'''
import json, os, sys
from pathlib import Path
work = Path(os.environ["SCAN_FIXTURES"])
args = sys.argv[1:]
with (work / "calls").open("a") as log:
    log.write(json.dumps({"args": args, "clock": int((work / "clock").read_text())}) + "\n")
command = " ".join(args[:2])
digest = "sha256:" + "a" * 64
repo = args[args.index("--repository-name") + 1] if "--repository-name" in args else "aiw-api"
if command.startswith("inspector2 "):
    criteria = json.loads(args[args.index("--filter-criteria") + 1])
    repo = (criteria["resourceId"][0]["value"].split("repository/", 1)[1].rsplit("/", 1)[0]
            if "resourceId" in criteria else criteria["ecrImageRepositoryName"][0]["value"])
if command == "ecr batch-get-image":
    print(json.dumps({"failures": [], "images": [{
        "imageManifestMediaType": "application/vnd.oci.image.index.v1+json",
        "imageId": {"imageDigest": "sha256:" + "b" * 64},
        "imageManifest": json.dumps({"manifests": [{"digest": digest,
            "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "platform": {"os": "linux", "architecture": "arm64"}}]})}]}))
    sys.exit(0)
counter = work / (repo + "-attempt")
attempt = int(counter.read_text()) if counter.exists() else 0
tick_file = work / (repo + "-tick")
clock = (work / "clock").read_text()
final_read = False
if command == "ecr describe-image-scan-findings":
    assert digest in args[args.index("--image-id") + 1]
    final_read = tick_file.exists() and tick_file.read_text() == clock
    if not final_read:
        attempt += 1
        tick_file.write_text(clock)
    counter.write_text(str(attempt))
    key = "ecr"
elif command in {"inspector2 list-coverage", "inspector2 list-findings"}:
    criteria = json.loads(args[args.index("--filter-criteria") + 1])
    if command.endswith("list-coverage"):
        assert criteria["resourceId"] == [{"comparison": "EQUALS", "value":
            f"arn:aws:ecr:us-east-1:123456789012:repository/{repo}/{digest}"}]
        key = "coverage"
    else:
        assert criteria["ecrImageHash"] == [{"comparison": "EQUALS", "value": digest}]
        assert criteria["findingStatus"] == [{"comparison": "EQUALS", "value": "ACTIVE"}]
        assert {entry["value"] for entry in criteria["severity"]} == {"HIGH", "CRITICAL"}
        key = "findings"
else:
    raise AssertionError("unexpected AWS call: " + command)
rounds = json.loads((work / "responses.json").read_text())
response = rounds[min(attempt - 1, len(rounds) - 1)][key]
if os.environ["SCAN_SCENARIO"] == "final-ecr-critical" and final_read:
    response = {"imageScanStatus": {"status": "COMPLETE"},
                "imageScanFindings": {"findingSeverityCounts": {"CRITICAL": 1}}}
if "error" in response:
    print(response["error"], file=sys.stderr)
    sys.exit(42)
if key == "coverage":
    response = json.loads(json.dumps(response).replace("repository/aiw-api/", f"repository/{repo}/"))
print(json.dumps(response))
''')
    if lane == "workflow":
        workflow = yaml.safe_load((ROOT / ".github/workflows/deploy-staging.yml").read_text())
        script = next(step["run"] for step in workflow["jobs"]["deploy"]["steps"]
                      if step.get("name") == "Require clean ECR scans for OCI arm64 images")
    else:
        source = (ROOT / "deploy/aws/release_fast_lane.sh").read_text()
        script = source.split("\nscan)\n", 1)[1].split("\nrender)\n", 1)[0].removesuffix(";;")
    result = subprocess.run(["bash", "-c", r'''
set -euo pipefail
aws() { "$SCAN_PYTHON" "$SCAN_STUB" "$@"; }
date() { if [[ "$*" == +%s ]]; then cat "$SCAN_FIXTURES/clock"; else command date "$@"; fi; }
sleep() {
  printf 'poll\n' >>"$SCAN_FIXTURES/sleeps"
  SECONDS=$((SECONDS + $1))
  printf '%s' "$(($(cat "$SCAN_FIXTURES/clock") + $1))" >"$SCAN_FIXTURES/clock"
}
''' + script], cwd=ROOT, env={**os.environ, "BASH_ENV": "/dev/null", "SCAN_FIXTURES": str(tmp_path),
        "SCAN_SCENARIO": scenario,
        "SCAN_PYTHON": sys.executable, "SCAN_STUB": str(stub), "WORK": str(tmp_path),
        "RUNNER_TEMP": str(tmp_path), "AWS_REGION": "us-east-1", "AWS_ACCOUNT_ID": "123456789012",
        "AIW_AWS_ACCOUNT_ID": "123456789012",
        "GITHUB_ENV": str(tmp_path / "env"), "PUSH_SCAN_STARTED_AT": "0",
        "SHA": "c" * 40, "RELEASE_SHA": "c" * 40, "DEPLOY_API_WORKER": "true", "DEPLOY_APP": "false"},
        capture_output=True, text=True, timeout=30)
    output = result.stdout + result.stderr
    assert (result.returncode == 0) is (error is None), output
    if error:
        assert error in output, output
    if scenario == "shared-titles":
        for title in ("Shared HIGH title", "ECR only HIGH title", "Inspector only HIGH title"):
            assert output.splitlines().count(title) == 1, output
    sleeps = tmp_path / "sleeps"
    expected_polls = polls * (2 if lane == "fast_lane" and error is None and not scenario.startswith("fresh-") else 1)
    if scenario == "late-clean" and lane == "fast_lane":
        expected_polls = 87
    assert (len(sleeps.read_text().splitlines()) if sleeps.exists() else 0) == expected_polls
    records = [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]
    calls = [record["args"] for record in records]
    if error is None:
        assert [call[:2] for call in calls[-3:]] == [
            ["inspector2", "list-coverage"], ["inspector2", "list-findings"], ["ecr", "describe-image-scan-findings"],
        ]
        assert len({record["clock"] for record in records[-3:]}) == 1
    if scenario in {"clean-settled", "on-push-clean", "old-clean-utc-offset"}:
        assert int((tmp_path / "aiw-api-attempt").read_text()) == 1
    if scenario in {"fresh-clean", "fresh-negative-offset", "fresh-positive-offset", "fresh-clock-skew", "late-clean"}:
        stamp = datetime.fromisoformat(coverage["coveredResources"][0]["lastScannedAt"])
        assert records[-1]["clock"] - stamp.timestamp() >= 120
        assert "scan quiet period:" in output
    for index, call in enumerate(calls):
        if call[:2] == ["inspector2", "list-findings"]:
            assert calls[index - 1][:2] == ["inspector2", "list-coverage"]
    if scenario.startswith("delayed-"):
        assert int((tmp_path / "aiw-api-attempt").read_text()) == 2
