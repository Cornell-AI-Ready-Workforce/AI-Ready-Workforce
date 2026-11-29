"""Replace organization entry settings using a platform-operator token."""
import argparse
import json
import os
import sys
from urllib.parse import quote

import httpx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--org", required=True)
    parser.add_argument("--study-run")
    parser.add_argument("--open-run")
    parser.add_argument("--completion-url")
    parser.add_argument("--completion-code")
    parser.add_argument("--base-url", default=os.getenv("AIW_API_BASE_URL", "http://127.0.0.1:8881"))
    args = parser.parse_args()
    token = os.getenv("AIW_OPERATOR_TOKEN")
    if not token:
        parser.error("Set AIW_OPERATOR_TOKEN to a platform-operator access token")
    try:
        with httpx.Client(base_url=args.base_url, headers={"Authorization": f"Bearer {token}"}, timeout=30) as client:
            response = client.put(f"/v1/operator/organizations/{quote(args.org, safe='')}/entry", json={
                "study_entry_run_id": args.study_run or None,
                "open_entry_run_id": args.open_run or None,
                "study_completion_redirect_url": args.completion_url or None,
                "study_completion_code": args.completion_code or None,
            })
            response.raise_for_status()
            print(json.dumps(response.json(), indent=2))
    except httpx.HTTPStatusError as exc:
        print(f"Entry configuration failed (HTTP {exc.response.status_code}). Check the organization and its run IDs.", file=sys.stderr)
        return 1
    except httpx.RequestError:
        print("Entry API is unreachable. Check AIW_API_BASE_URL.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
