#!/usr/bin/env bash

require_settled_scan() {
  local region="$1" account="$2" repo="$3" digest="$4" work="$5"
  local resource="arn:aws:ecr:$region:$account:repository/$repo/$digest"
  local scan="$work/$repo-scan.json" error="$work/$repo-scan.err"
  local coverage="$work/$repo-coverage.json" findings="$work/$repo-inspector-findings.json"
  local coverage_filter findings_filter attempt status blocked covered coverage_status ecr_titles
  local quiet_period_seconds=120 clock_skew_seconds=5 max_attempts=49
  local scan_read attempt_started_at remaining wait_message
  coverage_filter="$(jq -cn --arg resource "$resource" '{resourceId: [{comparison: "EQUALS", value: $resource}]}')" || return 1
  findings_filter="$(jq -cn --arg digest "$digest" --arg repo "$repo" '{
    ecrImageHash: [{comparison: "EQUALS", value: $digest}],
    ecrImageRepositoryName: [{comparison: "EQUALS", value: $repo}],
    findingStatus: [{comparison: "EQUALS", value: "ACTIVE"}],
    severity: [{comparison: "EQUALS", value: "HIGH"}, {comparison: "EQUALS", value: "CRITICAL"}]
  }')" || return 1

  for attempt in $(seq 1 "$max_attempts"); do
    attempt_started_at="$(date +%s)" || { echo "$repo could not read the system clock" >&2; return 1; }
    wait_message=""
    for scan_read in initial final; do
      if aws ecr describe-image-scan-findings --region "$region" --repository-name "$repo" \
        --image-id "imageDigest=$digest" --output json >"$scan" 2>"$error"; then
        status="$(jq -er '.imageScanStatus.status' "$scan")" || return 1
        case "$status" in
          COMPLETE|ACTIVE|IN_PROGRESS|PENDING) ;;
          FAILED|UNSUPPORTED_IMAGE|SCAN_ELIGIBILITY_EXPIRED|FINDINGS_UNAVAILABLE|LIMIT_EXCEEDED|IMAGE_ARCHIVED)
            echo "$repo scan failed in terminal state $status" >&2; return 1 ;;
          *) echo "$repo scan returned unknown state $status" >&2; return 1 ;;
        esac
        blocked="$(jq -r '
          ((.imageScanFindings.findingSeverityCounts // {}) | (.HIGH // 0) + (.CRITICAL // 0) > 0)
          or any(.imageScanFindings.findings[]?, .imageScanFindings.enhancedFindings[]?;
            .severity == "HIGH" or .severity == "CRITICAL")
        ' "$scan")" || return 1
        ecr_titles="$(jq -c '[.imageScanFindings | (.findings[]?, .enhancedFindings[]?)
          | select(.severity == "HIGH" or .severity == "CRITICAL") | .title // .name] | unique' "$scan")" || return 1
        if [[ "$blocked" == true ]]; then
          echo "$repo has ECR HIGH/CRITICAL findings" >&2
          jq -r '.[]' <<<"$ecr_titles" >&2
        fi

        if [[ "$status" == COMPLETE || "$status" == ACTIVE ]]; then
          if [[ "$scan_read" == final ]]; then
            [[ "$blocked" != true ]] || return 1
            echo "$repo scan settled: quiet period passed, coverage/Inspector/ECR reads clean for $digest"
            return 0
          fi
          if ! aws inspector2 list-coverage --region "$region" --filter-criteria "$coverage_filter" \
            --output json >"$coverage" 2>"$error"; then
            echo "$repo Inspector coverage read failed:" >&2; cat "$error" >&2; return 1
          fi
          # Admission needs this coverage -> Inspector -> final ECR read order.
          if ! aws inspector2 list-findings --region "$region" --filter-criteria "$findings_filter" \
            --output json >"$findings" 2>"$error"; then
            echo "$repo Inspector findings read failed:" >&2; cat "$error" >&2; return 1
          fi
          jq -e '(.findings | type) == "array"' "$findings" >/dev/null || {
            echo "$repo invalid Inspector findings response" >&2; return 1;
          }
          if jq -e '.findings | length > 0' "$findings" >/dev/null; then
            echo "$repo has Inspector ACTIVE HIGH/CRITICAL findings" >&2
            jq -r --argjson seen "$ecr_titles" '([.findings[].title] | unique) - $seen | .[]' "$findings" >&2
            return 1
          fi
          [[ "$blocked" != true ]] || return 1
          covered="$(jq -c --arg resource "$resource" '
            [.coveredResources[] | select(.resourceId == $resource
              and .resourceType == "AWS_ECR_CONTAINER_IMAGE" and .scanType == "PACKAGE")]
            | if length <= 1 then .[0] // null else error("ambiguous Inspector coverage") end
          ' "$coverage")" || {
            echo "$repo invalid Inspector coverage response" >&2; return 1;
          }
          if [[ "$covered" != null ]]; then
            coverage_status="$(jq -r '.scanStatus | .statusCode + "/" + .reason' <<<"$covered")" || return 1
            case "$coverage_status" in
              ACTIVE/SUCCESSFUL|INACTIVE/SCAN_FREQUENCY_SCAN_ON_PUSH)
                if jq -e '.lastScannedAt != null' <<<"$covered" >/dev/null; then
                  remaining="$(jq -er --argjson now "$(date +%s)" --argjson started "$attempt_started_at" \
                    --argjson quiet "$quiet_period_seconds" --argjson skew "$clock_skew_seconds" '
                    .lastScannedAt
                    | capture("^(?<date>[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?<fraction>\\.[0-9]+)?(?<zone>Z|(?<sign>[+-])(?<hours>[0-9]{2}):(?<minutes>[0-9]{2}))$") as $parts
                    | ($parts.date + "Z" | fromdateiso8601) as $base
                    | if ($base | strftime("%Y-%m-%dT%H:%M:%S")) != $parts.date then
                        error("invalid calendar date") else . end
                    | (if $parts.zone == "Z" then 0 else
                        ($parts.hours | tonumber) as $hours | ($parts.minutes | tonumber) as $minutes
                        | if $hours > 23 or $minutes > 59 then error("invalid UTC offset") else
                            ($hours * 3600 + $minutes * 60) * (if $parts.sign == "-" then -1 else 1 end)
                          end
                      end) as $offset
                    | ($base + (("0" + ($parts.fraction // "")) | tonumber) - $offset) as $scanned
                    | if $scanned > ($now + $skew) then
                        error("Inspector lastScannedAt is in the future beyond allowed clock skew")
                      else [($quiet - ($started - $scanned)), 0] | max | ceil end
                  ' <<<"$covered")" || {
                    echo "$repo invalid Inspector lastScannedAt; check timestamp and system clock" >&2; return 1;
                  }
                  if (( remaining > 0 )); then
                    wait_message="$repo scan quiet period: ${remaining}s remaining at attempt start"
                    break
                  fi
                  continue
                fi ;;
              ACTIVE/PENDING_INITIAL_SCAN|ACTIVE/SCAN_IN_PROGRESS) ;;
              INACTIVE/*) echo "$repo Inspector coverage failed: $coverage_status" >&2; return 1 ;;
              *) echo "$repo Inspector coverage returned unknown state $coverage_status" >&2; return 1 ;;
            esac
          fi
        fi
        [[ "$blocked" != true ]] || return 1
      else
        if ! grep -q ScanNotFoundException "$error"; then
          echo "$repo describe-image-scan-findings failed:" >&2; cat "$error" >&2; return 1
        fi
        status=ScanNotFoundException
      fi
      break
    done
    echo "${wait_message:-$repo scan findings not settled (attempt $attempt/$max_attempts, ECR $status)}" >&2
    if (( attempt < max_attempts )); then sleep 15; fi
  done
  echo "$repo scan findings did not settle within $max_attempts attempts (last ECR status: $status)" >&2
  return 1
}
