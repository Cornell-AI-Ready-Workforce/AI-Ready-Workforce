"""Runtime provenance and a single authenticated, non-inference preflight."""

import hashlib
import json
import re
import ssl
import subprocess
import sys
import traceback
import urllib.error
import urllib.request
from pathlib import Path

from aiw_scoring.step_context_contract_v6 import StartRefusal

REPO = Path(__file__).resolve().parents[2]
# The platform repo root (packages/aiw-scoring/../..) holds the single .python-version (L525).
PLATFORM_ROOT = REPO.parents[1]


def print_code_frames(exc):
    for frame in traceback.extract_tb(exc.__traceback__):
        print(f"{frame.filename}:{frame.lineno}:{frame.name}", file=sys.stderr)


def provenance():
    sha = hashlib.sha256()
    for root in (REPO / "src/aiw_scoring", REPO / "schemas"):
        for path in sorted(root.rglob("*")):
            if (
                "__pycache__" in path.parts
                or path.suffix in (".pyc", ".pyo")
                or any(p.startswith(".env") for p in path.parts)
            ):
                continue
            if path.is_file():
                sha.update(str(path.relative_to(REPO)).encode() + b"\0")
                sha.update(path.read_bytes())
                sha.update(b"\0")
    return dict(
        python=sys.version,
        openssl=ssl.OPENSSL_VERSION,
        git_head=subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO, stderr=subprocess.DEVNULL
        )
        .decode()
        .strip(),
        src_sha256=sha.hexdigest(),
    )


def preflight(base, key, model):
    try:
        version = (PLATFORM_ROOT / ".python-version").read_text().strip()
        if not re.fullmatch(r"[0-9]+\.[0-9]+(\.[0-9]+)?", version):
            raise StartRefusal("preflight_failed: interpreter_version_invalid")
        # Compare at the precision the file declares: X.Y or X.Y.Z (L525 fix round 1).
        declared = version.split(".")
        if declared != [str(v) for v in sys.version_info[: len(declared)]]:
            raise StartRefusal("preflight_failed: interpreter_version_mismatch")
        context = ssl.create_default_context()
        print(
            f"ca_count={context.cert_store_stats()['x509_ca']} "
            f"python={sys.executable} openssl={ssl.OPENSSL_VERSION}",
            file=sys.stderr,
        )
        request = urllib.request.Request(
            base + "/models", headers={"Authorization": f"Bearer {key}"}, method="GET"
        )
        with urllib.request.urlopen(request, timeout=30, context=context) as response:
            if response.status != 200:
                raise StartRefusal(f"preflight_failed: models_status:{response.status}")
            data = json.loads(response.read())
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("data"), list)
            or not any(isinstance(row, dict) and row.get("id") == model for row in data["data"])
        ):
            raise StartRefusal("preflight_failed: model_not_listed")
        return context
    except StartRefusal:
        raise
    except urllib.error.HTTPError as exc:
        raise StartRefusal(f"preflight_failed: models_status:{exc.code}") from None
    except Exception as exc:
        reason = getattr(exc, "reason", exc)
        raise StartRefusal(f"preflight_failed: {type(reason).__name__}") from None
