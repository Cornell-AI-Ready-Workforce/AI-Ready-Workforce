"""The staging destroy guard must run before any change to the stack."""

import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize("protection", ["True", "None", "lookup-error", "False"])
def test_destroy_checks_protection_before_schedules_or_services(tmp_path, protection):
    log = tmp_path / "calls"
    aws = tmp_path / "aws"
    aws.write_text("""#!/bin/bash
echo "$3 $4" >> "$CALLS"
case "$3 $4" in
    "sts assume-role") echo 'key secret token' ;;
    "sts get-caller-identity") echo 123456789012 ;;
    "rds describe-db-instances")
        [[ "$*" == *"--db-instance-identifier aiw-staging-postgres "* ]] || exit 98
        [[ "$*" == *"--query DBInstances[0].DeletionProtection --output text"* ]] || exit 98
        [[ "$PROTECTION" != lookup-error ]] || exit 254
        echo "$PROTECTION" ;;
    *) exit 99 ;;
esac
""")
    aws.chmod(0o755)
    terraform = tmp_path / "terraform"
    terraform.write_text('#!/bin/bash\necho terraform >> "$CALLS"\nexit 99\n')
    terraform.chmod(0o755)
    result = subprocess.run(
        ["make", "staging-destroy", "AWS_STAGING_ACCOUNT_ID=123456789012",
         "AWS_STAGING_DEPLOYMENT_ROLE_ARN=fixture", f"AWS_STAGING_BACKEND_CONFIG={aws}",
         f"AWS_STAGING_TFVARS_FILE={aws}"],
        cwd=ROOT, capture_output=True, text=True, timeout=10,
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "CALLS": str(log),
             "CONFIRM_STAGING_DESTROY": "aiw-staging", "PROTECTION": protection},
    )
    # The stub refuses the first schedule read even when protection is off.
    assert result.returncode != 0
    expected = ["sts assume-role", "sts get-caller-identity", "rds describe-db-instances"]
    if protection == "False":
        expected.append("scheduler get-schedule")
    else:
        assert "deletion protection" in result.stderr
        assert "aiw-staging-postgres-final" in result.stderr
    assert log.read_text().splitlines() == expected
