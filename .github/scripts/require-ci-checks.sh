#!/usr/bin/env bash
set -euo pipefail

{
  echo '| Check | Result |'
  echo '| --- | --- |'
  printf '| Plan | %s |\n' "$PLAN_RESULT"
  printf '| Workflow validation | %s |\n' "$CHECKS_RESULT"
  printf '| Backend checks | %s |\n' "$BACKEND_CHECKS_RESULT"
  printf '| Backend tests | %s |\n' "$BACKEND_TESTS_RESULT"
  printf '| Scoring tests | %s |\n' "$SCORING_TESTS_RESULT"
  printf '| Frontend tests | %s |\n' "$FRONTEND_CHECKS_RESULT"
  printf '| Frontend build | %s |\n' "$FRONTEND_BUILD_RESULT"
  printf '| Tenancy suite | %s |\n' "$RELEASE_CHECKS_RESULT"
  printf '| Release smoke | %s |\n' "$RELEASE_SMOKE_RESULT"
} >> "$GITHUB_STEP_SUMMARY"
test "$PLAN_RESULT" = success
test "$CHECKS_RESULT" = success
case "$RUN_PLATFORM" in
  true) expected=success ;;
  false) expected=skipped ;;
  *) echo 'Missing or invalid CI plan' >&2; exit 1 ;;
esac
case "$RUN_PLATFORM:$FRONTEND_MODE" in
  true:full) frontend_tests=success ;;
  true:skip | false:*) frontend_tests=skipped ;;
  *) echo 'Missing or invalid frontend mode' >&2; exit 1 ;;
esac
case "$RUN_PLATFORM:$RUN_TENANCY" in
  true:true) tenancy=success ;;
  true:false | false:false) tenancy=skipped ;;
  *) echo 'Missing or invalid tenancy plan' >&2; exit 1 ;;
esac
for pair in "$BACKEND_CHECKS_RESULT:$expected" "$BACKEND_TESTS_RESULT:$expected" \
  "$SCORING_TESTS_RESULT:$expected" \
  "$FRONTEND_CHECKS_RESULT:$frontend_tests" "$FRONTEND_BUILD_RESULT:$expected" \
  "$RELEASE_CHECKS_RESULT:$tenancy" "$RELEASE_SMOKE_RESULT:$expected"; do
  if [[ "${pair%%:*}" != "${pair#*:}" ]]; then
    echo "CI expected ${pair#*:} but received ${pair%%:*}" >&2
    exit 1
  fi
done
