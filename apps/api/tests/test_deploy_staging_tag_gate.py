from copy import deepcopy
import json
import os
import subprocess

import pytest

from test_deploy_staging_workflow import _workflow


RELEASE_SHA = "a" * 40
SIGNER = "operator@example.com"
OTHER_SIGNER = "other@example.com"
ALLOWLIST = f"second@example.com,{SIGNER}"
MOVED_TAG = "Release tag no longer matches the verified release"
ALLOWLIST_SETTING = "RELEASE_TAGGER_ALLOWLIST"


def _assert_release_failure_stops_deploy(workflow):
    jobs = workflow["jobs"]
    deploy = jobs["deploy"]
    assert deploy["needs"] == "validate"

    scopes = [("validate job", jobs["validate"]), ("deploy job", deploy)]
    scopes.extend(
        (f"deploy step {step.get('name', index)}", step)
        for index, step in enumerate(deploy["steps"], start=1)
    )
    for label, settings in scopes:
        for key in ("if", "continue-on-error"):
            assert key not in settings, f"{label} must not set {key}"


def test_release_failure_stops_deploy():
    _assert_release_failure_stops_deploy(_workflow())


@pytest.mark.parametrize(
    ("step_name", "key", "value"),
    [
        ("Require an allowed release signer", "continue-on-error", True),
        ("Configure staging AWS credentials", "if", "always()"),
    ],
)
def test_release_failure_check_rejects_step_bypasses(step_name, key, value):
    workflow = deepcopy(_workflow())
    steps = workflow["jobs"]["deploy"]["steps"]
    step = next(step for step in steps if step.get("name") == step_name)
    step[key] = value

    with pytest.raises(AssertionError, match=f"{step_name}.*{key}"):
        _assert_release_failure_stops_deploy(workflow)


def _run_tag_step(tmp_path, script, revision, ref_type, overrides, **env):
    (tmp_path / "ref.json").write_text(json.dumps({"object": {"type": ref_type, "sha": "b" * 40}}))
    (tmp_path / "tag.json").write_text(json.dumps({
        "tag": revision,
        "verification": {"verified": True, "reason": "valid"},
        "object": {"type": "commit", "sha": RELEASE_SHA},
        "tagger": {"email": SIGNER},
        **overrides,
    }))
    return subprocess.run(
        ["bash", "-c", r'''
gh() {
  case "$*" in
    "api repos/test/repo/git/ref/tags/$REQUESTED_TAG") cat "$FIXTURES/ref.json" ;;
    "api repos/test/repo/git/tags/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb") cat "$FIXTURES/tag.json" ;;
    *) return 90 ;;
  esac
}
''' + script],
        env={
            **{name: value for name, value in os.environ.items() if name != ALLOWLIST_SETTING},
            "FIXTURES": str(tmp_path), "GITHUB_REPOSITORY": "test/repo",
            "REQUESTED_TAG": revision, "GITHUB_OUTPUT": str(tmp_path / "output"),
            **env,
        },
        capture_output=True, text=True, timeout=5,
    )


@pytest.mark.parametrize(
    ("tag", "ref_type", "overrides", "error"),
    [
        ("v0.1.1", "tag", {}, None),
        ("v0.1", "tag", {}, "vMAJOR.MINOR.PATCH"),
        ("v0.1.1", "commit", {}, "annotated"),
        ("v0.1.1", "tag", {"tag": "v0.0.9"}, "tag name v0.0.9 does not match v0.1.1"),
        ("v0.1.1", "tag", {"verification": {"verified": False, "reason": "valid"}}, "signature is not verified"),
        ("v0.1.1", "tag", {"verification": {"verified": True, "reason": "unknown_key"}}, "signature reason is unknown_key"),
        ("v0.1.1", "tag", {"object": {"type": "tag", "sha": RELEASE_SHA}}, "target type is tag"),
        ("v0.1.1", "tag", {"tagger": {"email": OTHER_SIGNER}}, None),
    ],
)
def test_revision_resolution_checks_tags_without_an_allowlist(tmp_path, tag, ref_type, overrides, error):
    script = _workflow()["jobs"]["validate"]["steps"][0]["run"]
    result = _run_tag_step(tmp_path, script, tag, ref_type, overrides)
    output = tmp_path / "output"
    assert (result.returncode == 0) is (error is None), result.stderr
    if error:
        assert error in result.stderr
        assert not output.exists()
    else:
        assert output.read_text() == f"sha={RELEASE_SHA}\n"


@pytest.mark.parametrize(
    ("revision", "ref_type", "overrides", "allowlist", "error"),
    [
        ("v0.1.1", "tag", {}, ALLOWLIST, None),
        ("v0.1.1", "tag", {"tagger": {"email": OTHER_SIGNER}}, ALLOWLIST, ALLOWLIST_SETTING),
        ("v0.1.1", "tag", {"tagger": {"email": ""}}, ALLOWLIST + ",", ALLOWLIST_SETTING),
        ("v0.1.1", "tag", {"object": {"type": "commit", "sha": "c" * 40}}, ALLOWLIST, MOVED_TAG),
        ("v0.1.1", "tag", {"verification": {"verified": False, "reason": "unknown_key"}}, ALLOWLIST, MOVED_TAG),
        ("v0.1.1", "tag", {"tag": "v0.0.9"}, ALLOWLIST, MOVED_TAG),
        ("v0.1.1", "commit", {}, ALLOWLIST, "Cannot re-read the annotated release tag"),
        ("v0.1.1", "tag", {}, " ", ALLOWLIST_SETTING),
        (RELEASE_SHA, "unexpected", {}, "", ALLOWLIST_SETTING),
        (RELEASE_SHA, "unexpected", {}, ALLOWLIST, None),
    ],
)
def test_first_deploy_step_checks_the_signer_and_reconfirms_the_tag(
    tmp_path, revision, ref_type, overrides, allowlist, error,
):
    workflow = _workflow()
    validate, deploy = (workflow["jobs"][job] for job in ("validate", "deploy"))
    assert "environment" not in validate
    assert deploy["environment"] == "staging"
    step = deploy["steps"][0]
    assert step["name"] == "Require an allowed release signer"
    assert step["env"] == {
        ALLOWLIST_SETTING: "$" + "{{ secrets.RELEASE_TAGGER_ALLOWLIST }}",
        "GH_TOKEN": "$" + "{{ github.token }}",
    }

    result = _run_tag_step(
        tmp_path, step["run"], revision, ref_type, overrides,
        RELEASE_SHA=RELEASE_SHA, RELEASE_TAGGER_ALLOWLIST=allowlist,
    )
    assert result.returncode == (1 if error else 0), result.stderr
    if error:
        assert error in result.stderr
    assert SIGNER not in result.stdout + result.stderr
    assert OTHER_SIGNER not in result.stdout + result.stderr
    assert "second@example.com" not in result.stdout + result.stderr
    assert not (tmp_path / "output").exists()
