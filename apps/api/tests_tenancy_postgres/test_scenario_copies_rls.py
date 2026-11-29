"""Assignment copies and their consumers stay within the verified tenant."""
import os
from pathlib import Path
import subprocess
import sys
import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_copy_consumers_and_adoption_obey_forced_tenant_scope(runtime_role_url):
    env = {**os.environ, 'AIW_DATABASE_URL': runtime_role_url, 'AIW_SKIP_STARTUP_PROBE': 'false',
        'AIW_PLATFORM_OPERATOR_EMAILS': '["operator@cornell.edu"]', 'AIW_PLATFORM_OPERATOR_PASSWORD': 'operator-password-test',
        'AIW_JWT_SIGNING_KEYS': '{"v1":"tenancy-test-signing-key-00000000"}', 'AIW_MODEL_PROVIDER': 'smoke',
        'PYTHONPATH': os.pathsep.join(('apps/api', 'apps/api/tests'))}
    result = subprocess.run([sys.executable, str(Path(__file__).with_name('scenario_modes_probe.py'))], env=env,
                            capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stdout + result.stderr
    print(result.stdout.strip())
