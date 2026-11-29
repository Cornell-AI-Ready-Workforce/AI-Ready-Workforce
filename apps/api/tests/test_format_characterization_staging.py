"""Pin the binary envelope handed from shell completion to persistence."""

import base64
import hashlib
from unittest.mock import patch

from app.services.candidate_workspace_tool_invocations import complete_shell_tool_invocation
from format_characterization_helpers import (
    SESSION_ID, assert_golden, case_input, encoded,
)


def project():
    case = case_input("base64")
    data = case["content"]["data"]
    decoded = base64.b64decode(data)
    invocation = {"invocation_id": "60000000-0000-0000-0000-000000000006", "tool_name": "shell",
                  "tenant_id": "tenant_a", "session_id": SESSION_ID}
    result = {"ok": True, "exit_code": 0, "stdout": "中 😀", "stderr": "", "runtime_ms": 12,
              "runtime_backend": "local_subprocess", "generated_files": [{
                  "path": case["metadata"]["path"], "content_base64": data,
                  "sha256": hashlib.sha256(decoded).hexdigest(), "size_bytes": len(decoded),
              }]}
    # Capture the real normalization output immediately before the atomic DB write.
    with patch("app.services.candidate_workspace_tool_invocations.store.complete_candidate_workspace_shell_tool_invocation",
               side_effect=lambda **kwargs: kwargs):
        return complete_shell_tool_invocation(invocation, result)


def test_binary_staging_bytes():
    assert_golden("staging", "base64", encoded(project()))
