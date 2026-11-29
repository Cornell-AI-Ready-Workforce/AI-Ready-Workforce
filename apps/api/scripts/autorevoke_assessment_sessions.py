from __future__ import annotations

import argparse

from app.services.assessment_autorevoke import sweep_expired_assessment_participants


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    count = sweep_expired_assessment_participants(dry_run=args.dry_run)
    print(f"assessment-autorevoke: {'eligible' if args.dry_run else 'revoked'}={count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
