import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest


@pytest.mark.parametrize("provider", ["litellm", "smoke"])
def test_api_startup_completes_provider_import_on_main_thread(provider, tmp_path):
    """A cold API process must finish SDK initialization before serving requests."""
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent("""
            import json
            from pathlib import Path
            import sys
            import threading

            import_threads = []
            forbidden_io = []

            def audit(event, args):
                if event in {"socket.connect", "socket.getaddrinfo"}:
                    forbidden_io.append(event)
                    raise AssertionError("startup must not use the network")
                if event == "open" and isinstance(args[0], str):
                    if Path(args[0]).name in {".env", ".env.local"}:
                        forbidden_io.append("dotenv")
                        raise AssertionError("startup must not read dotenv files")
                if event == "import" and args[0].split(".")[0] == "litellm":
                    import_threads.append(threading.current_thread() is threading.main_thread())

            sys.addaudithook(audit)
            import app.main

            sdk = sys.modules.get("litellm")
            required_modules = (
                "litellm", "litellm.rust_bridge.catalog",
                "litellm.cost_calculator", "litellm.exceptions",
            )
            print(json.dumps({
                "loaded": sdk is not None,
                "complete": all(
                    name in sys.modules and not sys.modules[name].__spec__._initializing
                    for name in required_modules
                ),
                "content_policy_error": sdk is not None and "ContentPolicyViolationError" in vars(sdk),
                "import_threads": import_threads,
                "forbidden_io": forbidden_io,
            }))
        """)],
        cwd=tmp_path,
        env={
            # Preserve interpreter loaders without inheriting application config.
            **{
                name: os.environ[name]
                for name in (
                    "PATH", "LD_LIBRARY_PATH", "LD_PRELOAD", "PYTHONHOME",
                    "DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH",
                    "DYLD_FRAMEWORK_PATH", "DYLD_FALLBACK_FRAMEWORK_PATH",
                    "DYLD_INSERT_LIBRARIES",
                )
                if name in os.environ
            },
            "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
            "AIW_MODEL_PROVIDER": provider,
            "AIW_DATABASE_URL": "postgresql+psycopg://unused:unused@127.0.0.1:1/unused",
            "AIW_SKIP_STARTUP_PROBE": "true",
            "AIW_JWT_SIGNING_KEYS": json.dumps({"v1": "b" * 64}),
            "LITELLM_MODE": "PRODUCTION",
            "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    state = json.loads(result.stdout)
    assert state["forbidden_io"] == []
    if provider == "litellm":
        assert state["loaded"], "LiteLLM was not imported during API startup"
        assert state["complete"], "LiteLLM modules are missing or partially initialized"
        assert state["content_policy_error"]
        assert state["import_threads"] and all(state["import_threads"])
    else:
        assert not state["loaded"]
        assert state["import_threads"] == []
