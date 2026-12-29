# Assignment names

Last verified: 2026-12-28

A library push once left the saved scenario name of a `follow_latest` assignment unchanged.
These two one-shots correct the rows from before the fix. They change no schema and need no
particular `alembic_version`; the `mode` column must exist ([assignment modes](assignment-modes.md)).

Roll the API that carries the fix first. The old API makes a row stale again at the next library rename.

1. Run `deploy/aws/release_fast_lane.sh schema-one-shot-assignment-names-read <sha>`.
   It is read only. It prints one line for each row that would change: the tenant, assignment, run,
   old name and new name, and whether the run title changes too. The last line has a digest of the list.
2. Show the lines to the owner. Continue only with the owner's approval, and only if the digest equals
   `approved` in `assignment-names.sql`. For another list, commit its digest there and release that commit.
3. Run `deploy/aws/release_fast_lane.sh schema-one-shot-assignment-names <sha>`.
   It compares the locked rows with the approved digest. If they differ, it stops and changes nothing.
4. Repeat step 1. It must report `0 names, 0 run titles`.

A run title changes only when it equals the old saved name. Pinned and removed assignments,
and the names stored with past employee uploads, stay as they are.

Reverse: the log of step 3 holds each old name. Write a new one-shot that restores them.
