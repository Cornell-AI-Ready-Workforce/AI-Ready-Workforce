"""Provision the operator catalog using an explicit platform-operator token."""
import argparse
import json
import os
import sys
from uuid import UUID

import httpx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('create', 'register'))
    parser.add_argument('--family', type=UUID)
    parser.add_argument('--slug')
    parser.add_argument('--available-to', default='all')
    parser.add_argument('--base-url', default=os.getenv('AIW_API_BASE_URL', 'http://127.0.0.1:8881'))
    args = parser.parse_args()
    token = os.getenv('AIW_OPERATOR_TOKEN')
    if not token:
        parser.error('Set AIW_OPERATOR_TOKEN to a platform-operator access token')
    try:
        with httpx.Client(base_url=args.base_url, headers={'Authorization': f'Bearer {token}'}, timeout=30) as client:
            if args.operation == 'create':
                response = client.post('/v1/operator/scenario-library')
            else:
                if not args.family or not args.slug:
                    parser.error('register requires --family and --slug')
                organization_id = None
                if args.available_to != 'all':
                    offset = 0
                    while True:
                        page = client.get('/v1/operator/organizations', params={'offset': offset, 'limit': 100})
                        page.raise_for_status()
                        payload = page.json()
                        organization_id = next((row['organization_id'] for row in payload['items'] if row['slug'] == args.available_to), None)
                        offset += len(payload['items'])
                        if organization_id or not payload['items'] or offset >= payload['total']:
                            break
                    if organization_id is None:
                        parser.error('AVAILABLE_TO organization slug does not exist')
                response = client.put(f'/v1/operator/scenarios/{args.family}/registration', json={
                    'slug': args.slug, 'availability': 'restricted' if organization_id else 'all',
                    'organization_id': organization_id})
            response.raise_for_status()
            print(json.dumps(response.json(), indent=2))
    except httpx.HTTPStatusError as exc:
        print(f'Scenario operation failed (HTTP {exc.response.status_code}). Check the library, family, and availability.', file=sys.stderr)
        return 1
    except httpx.RequestError:
        print('Scenario API is unreachable. Check AIW_API_BASE_URL.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
