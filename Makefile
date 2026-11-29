.PHONY: create-scenario-library register-scenario run dump-openapi db-up db-down db-reset migrate migrate-all provision-runtime-role runtime-role-check migrate-check-postgres audit-prev-hash-uniqueness-check migration-head-check managed-provider-smoke audit-chain-check fairness-smoke-artifact-check evaluator-conformance-check assessment-calibration-sample-check assistant-mode-gate rebrand-contract-check session-runtime-image session-runtime-smoke runtime-profile-smoke candidate-workspace-demo-gate candidate-workspace-live-qa candidate-workspace-permission-live-qa qa-db-up qa-stack qa-stack-down qa-library-fixture aws-template-check aws-task-definition-preflight aws-deploy-preflight aws-first-boot aws-first-boot-dry-run staging-destroy api-run worker-run dev-stack demo-stack demo-stack-check demo-org-cleanup demo-org-cleanup-check frontend-smoke import-authored-assessment mint-variant curate-sync publish-family batch-participants seed-internal-testing generator-e2e-smoke console-retirement-check demo-gate production-pilot-gate production-pilot-remote-gate analytics-delivery-check tenancy-gate two-tenant-smoke

SESSION_RUNTIME_DOCKER_CONFIG ?= $(CURDIR)/deploy/session-runtime/docker-config
SESSION_RUNTIME_DOCKER_IMAGE ?= aiw-session-runtime:latest
SESSION_RUNTIME_PROFILE ?= candidate-python-data-v1
QA_DATABASE_CONTAINER ?= aiw-qa-postgres
QA_DATABASE_PORT ?= 55433
QA_DATABASE_OWNER_URL ?= postgresql+psycopg://aiw:aiw@127.0.0.1:$(QA_DATABASE_PORT)/aiw
QA_DATABASE_URL ?= postgresql+psycopg://aiw_app:aiw_app@127.0.0.1:$(QA_DATABASE_PORT)/aiw
CANDIDATE_WORKSPACE_LIVE_QA_MODE ?= inline-cowork
AWS_STAGING_TERRAFORM_DIR ?= deploy/aws/terraform/staging
AWS_STAGING_BACKEND_CONFIG ?= $(AWS_STAGING_TERRAFORM_DIR)/backend.hcl
AWS_STAGING_TFVARS_FILE ?= $(AWS_STAGING_TERRAFORM_DIR)/terraform.tfvars
AWS_STAGING_ACCOUNT_ID ?=
AWS_STAGING_REGION ?= us-east-1
AWS_STAGING_DEPLOYMENT_ROLE_ARN ?=
AWS_STAGING_ECS_CLUSTER ?= aiw-staging
-include apps/api/scripts/Makefile.prepush

run:
	uv run uvicorn app.main:app --app-dir apps/api --reload

dump-openapi:
	uv run python apps/api/scripts/dump_openapi.py

seed-internal-testing:
	bash -c 'set -euo pipefail; API_DIR="apps/api"; if [[ -f "$$API_DIR/.env.local" ]]; then set -a; source "$$API_DIR/.env.local"; set +a; elif [[ -f "$$API_DIR/.env" ]]; then set -a; source "$$API_DIR/.env"; set +a; fi; uv run python apps/api/scripts/seed_internal_testing.py $(SEED_INTERNAL_TESTING_ARGS)'

db-up:
	docker compose up -d postgres

db-down:
	docker compose down

db-reset:
	docker compose down -v
	docker compose up -d postgres

migrate-check-postgres:
	uv run python apps/api/scripts/guard_postgres_migration_target.py

migrate: migrate-check-postgres
	cd apps/api && uv run alembic -c alembic.ini upgrade head
	$(MAKE) audit-prev-hash-uniqueness-check

migrate-all: migrate
	uv run python apps/api/scripts/migrate_all_isolated.py $(if $(TENANT_ID),--tenant-id $(TENANT_ID),)

audit-prev-hash-uniqueness-check:
	uv run python apps/api/scripts/check_audit_prev_hash_uniqueness.py

provision-runtime-role:
	bash -c 'set -euo pipefail; API_DIR="apps/api"; if [[ -f "$$API_DIR/.env.local" ]]; then set -a; source "$$API_DIR/.env.local"; set +a; elif [[ -f "$$API_DIR/.env" ]]; then set -a; source "$$API_DIR/.env"; set +a; fi; uv run python apps/api/scripts/provision_runtime_role.py'

runtime-role-check:
	bash -c 'set -euo pipefail; API_DIR="apps/api"; CALLER_AIW_DATABASE_URL="$${AIW_DATABASE_URL:-}"; CALLER_AIW_DATABASE_OWNER_URL="$${AIW_DATABASE_OWNER_URL:-}"; if [[ -f "$$API_DIR/.env.local" ]]; then set -a; source "$$API_DIR/.env.local"; set +a; elif [[ -f "$$API_DIR/.env" ]]; then set -a; source "$$API_DIR/.env"; set +a; fi; if [[ -n "$$CALLER_AIW_DATABASE_URL" ]]; then export AIW_DATABASE_URL="$$CALLER_AIW_DATABASE_URL"; fi; if [[ -n "$$CALLER_AIW_DATABASE_OWNER_URL" ]]; then export AIW_DATABASE_OWNER_URL="$$CALLER_AIW_DATABASE_OWNER_URL"; fi; uv run python apps/api/scripts/check_runtime_role.py'

migration-head-check:
	bash -c 'set -euo pipefail; API_DIR="apps/api"; CALLER_AIW_DATABASE_URL="$${AIW_DATABASE_URL:-}"; CALLER_AIW_DATABASE_OWNER_URL="$${AIW_DATABASE_OWNER_URL:-}"; if [[ -f "$$API_DIR/.env.local" ]]; then set -a; source "$$API_DIR/.env.local"; set +a; elif [[ -f "$$API_DIR/.env" ]]; then set -a; source "$$API_DIR/.env"; set +a; fi; if [[ -n "$$CALLER_AIW_DATABASE_URL" ]]; then export AIW_DATABASE_URL="$$CALLER_AIW_DATABASE_URL"; fi; if [[ -n "$$CALLER_AIW_DATABASE_OWNER_URL" ]]; then export AIW_DATABASE_OWNER_URL="$$CALLER_AIW_DATABASE_OWNER_URL"; fi; uv run python apps/api/scripts/check_migration_head.py'

managed-provider-smoke:
	bash -c 'set -euo pipefail; API_DIR="apps/api"; if [[ -f "$$API_DIR/.env.local" ]]; then set -a; source "$$API_DIR/.env.local"; set +a; elif [[ -f "$$API_DIR/.env" ]]; then set -a; source "$$API_DIR/.env"; set +a; fi; uv run python apps/api/scripts/check_managed_provider.py'

audit-chain-check:
	bash -c 'set -euo pipefail; API_DIR="apps/api"; CALLER_AIW_DATABASE_URL="$${AIW_DATABASE_URL:-}"; CALLER_AIW_DATABASE_OWNER_URL="$${AIW_DATABASE_OWNER_URL:-}"; if [[ -f "$$API_DIR/.env.local" ]]; then set -a; source "$$API_DIR/.env.local"; set +a; elif [[ -f "$$API_DIR/.env" ]]; then set -a; source "$$API_DIR/.env"; set +a; fi; if [[ -n "$$CALLER_AIW_DATABASE_URL" ]]; then export AIW_DATABASE_URL="$$CALLER_AIW_DATABASE_URL"; fi; if [[ -n "$$CALLER_AIW_DATABASE_OWNER_URL" ]]; then export AIW_DATABASE_OWNER_URL="$$CALLER_AIW_DATABASE_OWNER_URL"; fi; uv run python apps/api/scripts/verify_tenant_audit_chain.py --tenant-id "$${AIW_DEDICATED_TENANT_ID:-$${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}}"'

fairness-smoke-artifact-check:
	bash -c 'set -euo pipefail; API_DIR="apps/api"; CALLER_AIW_DATABASE_URL="$${AIW_DATABASE_URL:-}"; CALLER_AIW_DATABASE_OWNER_URL="$${AIW_DATABASE_OWNER_URL:-}"; if [[ -f "$$API_DIR/.env.local" ]]; then set -a; source "$$API_DIR/.env.local"; set +a; elif [[ -f "$$API_DIR/.env" ]]; then set -a; source "$$API_DIR/.env"; set +a; fi; if [[ -n "$$CALLER_AIW_DATABASE_URL" ]]; then export AIW_DATABASE_URL="$$CALLER_AIW_DATABASE_URL"; fi; if [[ -n "$$CALLER_AIW_DATABASE_OWNER_URL" ]]; then export AIW_DATABASE_OWNER_URL="$$CALLER_AIW_DATABASE_OWNER_URL"; fi; uv run python apps/api/scripts/check_fairness_smoke_artifact.py --create-run --tenant-id "$${AIW_DEDICATED_TENANT_ID:-$${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}}"'

evaluator-conformance-check:
	bash -c 'set -euo pipefail; API_DIR="apps/api"; CALLER_AIW_DATABASE_URL="$${AIW_DATABASE_URL:-}"; CALLER_AIW_DATABASE_OWNER_URL="$${AIW_DATABASE_OWNER_URL:-}"; if [[ -f "$$API_DIR/.env.local" ]]; then set -a; source "$$API_DIR/.env.local"; set +a; elif [[ -f "$$API_DIR/.env" ]]; then set -a; source "$$API_DIR/.env"; set +a; fi; if [[ -n "$$CALLER_AIW_DATABASE_URL" ]]; then export AIW_DATABASE_URL="$$CALLER_AIW_DATABASE_URL"; fi; if [[ -n "$$CALLER_AIW_DATABASE_OWNER_URL" ]]; then export AIW_DATABASE_OWNER_URL="$$CALLER_AIW_DATABASE_OWNER_URL"; fi; uv run python apps/api/scripts/check_evaluator_conformance_artifacts.py --require-artifacts --tenant-id "$${AIW_DEDICATED_TENANT_ID:-$${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}}"'

assessment-calibration-sample-check:
	bash -c 'set -euo pipefail; API_DIR="apps/api"; CALLER_AIW_DATABASE_URL="$${AIW_DATABASE_URL:-}"; CALLER_AIW_DATABASE_OWNER_URL="$${AIW_DATABASE_OWNER_URL:-}"; if [[ -f "$$API_DIR/.env.local" ]]; then set -a; source "$$API_DIR/.env.local"; set +a; elif [[ -f "$$API_DIR/.env" ]]; then set -a; source "$$API_DIR/.env"; set +a; fi; if [[ -n "$$CALLER_AIW_DATABASE_URL" ]]; then export AIW_DATABASE_URL="$$CALLER_AIW_DATABASE_URL"; fi; if [[ -n "$$CALLER_AIW_DATABASE_OWNER_URL" ]]; then export AIW_DATABASE_OWNER_URL="$$CALLER_AIW_DATABASE_OWNER_URL"; fi; CALIBRATION_TASK_FAMILY_ID_OVERRIDE="$(if $(FAMILY),$(FAMILY),$${AIW_ASSESSMENT_CALIBRATION_TASK_FAMILY_ID:-})"; uv run python apps/api/scripts/check_calibration_sample.py --tenant-id "$${AIW_DEDICATED_TENANT_ID:-$${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}}" $${CALIBRATION_TASK_FAMILY_ID_OVERRIDE:+--task-family-id "$$CALIBRATION_TASK_FAMILY_ID_OVERRIDE"}'

assistant-mode-gate:
	uv run --extra dev python -m pytest apps/api/tests/test_assistant_policy.py -q
	cd apps/app && npm run test -- --run __tests__/app/session-page.test.tsx __tests__/components/candidate/cowork-prose.test.tsx __tests__/lib/candidate-client.test.ts

rebrand-contract-check:
	uv run python apps/api/scripts/check_rebrand_contract.py

.PHONY: import-contracts
import-contracts:
	uv run lint-imports

session-runtime-image:
	DOCKER_CONFIG="$(SESSION_RUNTIME_DOCKER_CONFIG)" docker build -f deploy/session-runtime/Dockerfile -t $${AIW_SESSION_EXECUTOR_DOCKER_IMAGE:-$(SESSION_RUNTIME_DOCKER_IMAGE)} .

session-runtime-smoke: session-runtime-image
	DOCKER_CONFIG="$(SESSION_RUNTIME_DOCKER_CONFIG)" uv run python apps/api/scripts/check_session_runtime.py --profile $${AIW_SESSION_EXECUTOR_RUNTIME_PROFILE:-candidate-python-data-v1} --image $${AIW_SESSION_EXECUTOR_DOCKER_IMAGE:-$(SESSION_RUNTIME_DOCKER_IMAGE)}

runtime-profile-smoke: session-runtime-image
	DOCKER_CONFIG="$(SESSION_RUNTIME_DOCKER_CONFIG)" uv run python apps/api/scripts/check_session_runtime.py --profile $${AIW_SESSION_EXECUTOR_RUNTIME_PROFILE:-$(SESSION_RUNTIME_PROFILE)} --image $${AIW_SESSION_EXECUTOR_DOCKER_IMAGE:-$(SESSION_RUNTIME_DOCKER_IMAGE)}

.PHONY: aws-auth-check
aws-auth-check:
	authmux status --provider aws

aws-template-check:
	uv run python apps/api/scripts/render_aws_deploy_templates.py --env-file deploy/aws/.env.example --allow-placeholder-values --output-dir /tmp/aiw-aws-rendered

aws-task-definition-preflight:
	uv run python apps/api/scripts/render_aws_deploy_templates.py --env-file $${AWS_ENV_FILE:-deploy/aws/.env} --output-dir $${AWS_RENDERED_OUT:-/tmp/aiw-aws-rendered} --task-definitions-only

aws-deploy-preflight:
	uv run python apps/api/scripts/render_aws_deploy_templates.py --env-file $${AWS_ENV_FILE:-deploy/aws/.env} --output-dir $${AWS_RENDERED_OUT:-/tmp/aiw-aws-rendered}

aws-first-boot:
	uv run python apps/api/scripts/aws_first_boot.py --env-file $${AWS_ENV_FILE:-deploy/aws/.env} --output-dir $${AWS_RENDERED_OUT:-/tmp/aiw-aws-rendered}

aws-first-boot-dry-run:
	uv run python apps/api/scripts/aws_first_boot.py --env-file deploy/aws/.env.example --output-dir $${AWS_RENDERED_OUT:-/tmp/aiw-aws-rendered} --allow-placeholder-values --dry-run

staging-destroy:
	@bash -c 'set -euo pipefail; \
		[[ "$${CONFIRM_STAGING_DESTROY:-}" == "aiw-staging" ]] || { echo "Set CONFIRM_STAGING_DESTROY=aiw-staging to continue." >&2; exit 2; }; \
		[[ -n "$(AWS_STAGING_ACCOUNT_ID)" ]] || { echo "Set AWS_STAGING_ACCOUNT_ID to the exact 12-digit staging account." >&2; exit 2; }; \
		[[ -n "$(AWS_STAGING_DEPLOYMENT_ROLE_ARN)" ]] || { echo "Set AWS_STAGING_DEPLOYMENT_ROLE_ARN to the bootstrap deployment role." >&2; exit 2; }; \
		[[ -f "$(AWS_STAGING_BACKEND_CONFIG)" ]] || { echo "Missing $(AWS_STAGING_BACKEND_CONFIG)." >&2; exit 2; }; \
		[[ -f "$(AWS_STAGING_TFVARS_FILE)" ]] || { echo "Missing $(AWS_STAGING_TFVARS_FILE)." >&2; exit 2; }; \
		read -r access_key secret_key session_token <<< "$$(aws --region "$(AWS_STAGING_REGION)" sts assume-role --role-arn "$(AWS_STAGING_DEPLOYMENT_ROLE_ARN)" --role-session-name aiw-staging-destroy --query "Credentials.[AccessKeyId,SecretAccessKey,SessionToken]" --output text)"; \
		[[ -n "$$access_key" && -n "$$secret_key" && -n "$$session_token" ]] || { echo "Failed to assume the staging deployment role." >&2; exit 2; }; \
		assumed_aws() { AWS_ACCESS_KEY_ID="$$access_key" AWS_SECRET_ACCESS_KEY="$$secret_key" AWS_SESSION_TOKEN="$$session_token" aws --region "$(AWS_STAGING_REGION)" "$$@"; }; \
		actual_account="$$(assumed_aws sts get-caller-identity --query Account --output text)"; \
		[[ "$$actual_account" == "$(AWS_STAGING_ACCOUNT_ID)" ]] || { echo "Refusing staging destroy in AWS account $$actual_account." >&2; exit 2; }; \
		for schedule in aiw-dedicated-analytics-delivery-hourly aiw-dedicated-audit-chain-nightly; do \
			if schedule_lookup="$$(assumed_aws scheduler get-schedule --group-name default --name "$$schedule" 2>&1)"; then \
				assumed_aws scheduler delete-schedule --group-name default --name "$$schedule"; \
			elif [[ "$$schedule_lookup" == *"ResourceNotFoundException"* ]]; then \
				echo "EventBridge schedule $$schedule is absent; treating it as already disabled."; \
			else \
				echo "$$schedule_lookup" >&2; exit 2; \
			fi; \
		done; \
		active_services=(); \
		draining_services=(); \
		for service in aiw-dedicated-api aiw-dedicated-worker aiw-dedicated-app; do \
			status="$$(assumed_aws ecs describe-services --cluster "$(AWS_STAGING_ECS_CLUSTER)" --services "$$service" --query "services[0].status" --output text)"; \
			if [[ "$$status" == "ACTIVE" ]]; then \
				assumed_aws ecs update-service --cluster "$(AWS_STAGING_ECS_CLUSTER)" --service "$$service" --desired-count 0 >/dev/null; \
				active_services+=("$$service"); \
			elif [[ "$$status" == "None" ]]; then \
				reason="$$(assumed_aws ecs describe-services --cluster "$(AWS_STAGING_ECS_CLUSTER)" --services "$$service" --query "failures[0].reason" --output text)"; \
				[[ "$$reason" == "MISSING" ]] || { echo "Could not resolve ECS service $$service: $$reason" >&2; exit 2; }; \
				echo "ECS service $$service is absent; treating it as already scaled to zero."; \
			elif [[ "$$status" == "DRAINING" ]]; then \
				draining_services+=("$$service"); \
			elif [[ "$$status" == "INACTIVE" ]]; then \
				echo "ECS service $$service is already inactive."; \
			else \
				echo "Unexpected ECS service status for $$service: $$status" >&2; exit 2; \
			fi; \
		done; \
		if (( $${#active_services[@]} )); then \
			assumed_aws ecs wait services-stable --cluster "$(AWS_STAGING_ECS_CLUSTER)" --services "$${active_services[@]}"; \
		fi; \
		if (( $${#draining_services[@]} )); then \
			for service in "$${draining_services[@]}"; do \
				assumed_aws ecs wait services-inactive --cluster "$(AWS_STAGING_ECS_CLUSTER)" --services "$$service"; \
			done; \
		fi; \
		empty_task_scans=0; \
		for task_scan in {1..12}; do \
			running_tasks_text="$$(assumed_aws ecs list-tasks --cluster "$(AWS_STAGING_ECS_CLUSTER)" --desired-status RUNNING --query "taskArns[]" --output text)"; \
			running_tasks=(); \
			while read -r -a task_page; do \
				running_tasks+=("$${task_page[@]}"); \
			done <<< "$$running_tasks_text"; \
			if (( $${#running_tasks[@]} )); then \
				empty_task_scans=0; \
				for task in "$${running_tasks[@]}"; do \
					assumed_aws ecs stop-task --cluster "$(AWS_STAGING_ECS_CLUSTER)" --task "$$task" --reason "staging-destroy cost cap" >/dev/null; \
				done; \
				for task in "$${running_tasks[@]}"; do \
					assumed_aws ecs wait tasks-stopped --cluster "$(AWS_STAGING_ECS_CLUSTER)" --tasks "$$task"; \
				done; \
				sleep 5; \
			else \
				((empty_task_scans += 1)); \
				if (( empty_task_scans >= 3 )); then break; fi; \
				quiet_delay_seconds=$$((15 * empty_task_scans)); \
				sleep "$$quiet_delay_seconds"; \
			fi; \
		done; \
		(( empty_task_scans >= 3 )) || { echo "ECS tasks did not remain quiescent across the 45-second visibility window." >&2; exit 2; }; \
		terraform -chdir="$(AWS_STAGING_TERRAFORM_DIR)" init -backend-config="$(abspath $(AWS_STAGING_BACKEND_CONFIG))"; \
		terraform -chdir="$(AWS_STAGING_TERRAFORM_DIR)" destroy -var-file="$(abspath $(AWS_STAGING_TFVARS_FILE))" \
			-target=aws_route53_record.app \
			-target=aws_route53_record.api \
			-target=aws_route53_record.app_tenants \
			-target=aws_lb_listener_rule.api_host \
			-target=aws_lb_listener.http \
			-target=aws_lb_listener.https \
			-target=aws_lb.main \
			-target=aws_db_instance.main \
			-target=aws_elasticache_replication_group.main \
			-target=aws_route.private_internet \
			-target=aws_nat_gateway.main \
			-target=aws_eip.nat'

api-run:
	bash apps/api/scripts/start_api.sh

worker-run:
	bash apps/api/scripts/start_worker.sh

dev-stack:
	bash apps/api/scripts/dev_stack.sh

demo-stack:
	AIW_SESSION_BINDING_SECRET="$${AIW_SESSION_BINDING_SECRET:-0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef}" bash apps/api/scripts/demo_stack.sh

demo-stack-check:
	bash -c 'set -euo pipefail; API_DIR="apps/api"; APP_DIR="apps/app"; CALLER_AIW_API_BASE_URL="$${AIW_API_BASE_URL:-}"; CALLER_AIW_APP_BASE_URL="$${AIW_APP_BASE_URL:-}"; CALLER_AIW_MODEL_PROVIDER="$${AIW_MODEL_PROVIDER:-}"; if [[ -f "$$API_DIR/.env.local" ]]; then set -a; source "$$API_DIR/.env.local"; set +a; elif [[ -f "$$API_DIR/.env" ]]; then set -a; source "$$API_DIR/.env"; set +a; fi; if [[ -f "$$APP_DIR/.env.local" ]]; then set -a; source "$$APP_DIR/.env.local"; set +a; elif [[ -f "$$APP_DIR/.env" ]]; then set -a; source "$$APP_DIR/.env"; set +a; fi; if [[ -n "$$CALLER_AIW_MODEL_PROVIDER" ]]; then export AIW_MODEL_PROVIDER="$$CALLER_AIW_MODEL_PROVIDER"; fi; if [[ -z "$${SSL_CERT_FILE:-}" ]]; then CERTIFI_CA_BUNDLE="$$(uv run python -m certifi 2>/dev/null || true)"; if [[ -n "$$CERTIFI_CA_BUNDLE" && -f "$$CERTIFI_CA_BUNDLE" ]]; then export SSL_CERT_FILE="$$CERTIFI_CA_BUNDLE"; fi; fi; if [[ -z "$${REQUESTS_CA_BUNDLE:-}" && -n "$${SSL_CERT_FILE:-}" ]]; then export REQUESTS_CA_BUNDLE="$$SSL_CERT_FILE"; fi; if [[ -z "$${AIW_BOOTSTRAP_TOKEN:-}" && -n "$${AIW_AUTH_BOOTSTRAP_TOKEN:-}" ]]; then export AIW_BOOTSTRAP_TOKEN="$${AIW_AUTH_BOOTSTRAP_TOKEN}"; fi; uv run python apps/api/scripts/check_demo_stack.py --api-base-url "$${CALLER_AIW_API_BASE_URL:-http://127.0.0.1:8881}" --app-base-url "$${CALLER_AIW_APP_BASE_URL:-http://127.0.0.1:3024}" --tenant-id "$${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}"'

demo-org-cleanup:
	uv run python apps/api/scripts/cleanup_dev_organizations.py --apply

demo-org-cleanup-check:
	uv run python apps/api/scripts/cleanup_dev_organizations.py --assert-clean

frontend-smoke:
	uv run python apps/api/scripts/staging_smoke.py --base-url $${AIW_API_BASE_URL:-http://localhost:8000} --tenant-id $${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}

create-scenario-library:
	uv run python apps/api/scripts/scenario_library.py create

register-scenario:
	@test -n "$(FAMILY)" -a -n "$(SLUG)" || { echo "FAMILY=<id> SLUG=<manifest-folder> are required" >&2; exit 2; }
	uv run python apps/api/scripts/scenario_library.py register --family "$(FAMILY)" --slug "$(SLUG)" --available-to "$(if $(AVAILABLE_TO),$(AVAILABLE_TO),all)"

.PHONY: set-org-entry
set-org-entry:
	@test -n "$(ORG)" || { echo "ORG=<id> is required" >&2; exit 2; }
	uv run python apps/api/scripts/set_org_entry.py --org "$(ORG)" --study-run "$(STUDY_RUN)" --open-run "$(OPEN_RUN)" --completion-url "$(COMPLETION_URL)" --completion-code "$(COMPLETION_CODE)"

import-authored-assessment:
	@test -n "$(MANIFEST)" || { echo "MANIFEST=<path/to/manifest.yaml> is required" >&2; exit 2; }
	uv run python apps/api/scripts/import_authored_assessment.py --manifest "$(MANIFEST)" $(if $(strip $(IDEMPOTENCY_SUFFIX)),--idempotency-suffix "$(IDEMPOTENCY_SUFFIX)") --base-url "$${AIW_API_BASE_URL:-http://127.0.0.1:8881}" $(if $(AIW_OPERATOR_TOKEN),,--bootstrap-token "$${AIW_BOOTSTRAP_TOKEN:-aiw-bootstrap-dev}" --tenant-id "$${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}")

mint-variant:
	@test -n "$(MANIFEST)" || { echo "MANIFEST=<path/to/manifest.yaml> is required" >&2; exit 2; }
	uv run python apps/api/scripts/mint_variant.py --manifest "$(MANIFEST)" $(if $(strip $(IDEMPOTENCY_SUFFIX)),--idempotency-suffix "$(IDEMPOTENCY_SUFFIX)") --base-url "$${AIW_API_BASE_URL:-http://127.0.0.1:8881}" --bootstrap-token "$${AIW_BOOTSTRAP_TOKEN:-aiw-bootstrap-dev}" --tenant-id "$${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}"

curate-sync:
	@test -n "$(FAMILY)" || { echo "FAMILY=<task-family-id> is required" >&2; exit 2; }
	@test -n "$(DIR)" || { echo "DIR=<materials-directory> is required" >&2; exit 2; }
	uv run python apps/api/scripts/curation_sync.py --family "$(FAMILY)" --dir "$(DIR)" --base-url "$${AIW_API_BASE_URL:-http://127.0.0.1:8881}" --bootstrap-token "$${AIW_BOOTSTRAP_TOKEN:-aiw-bootstrap-dev}" --tenant-id "$${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}"

publish-family:
	@test -n "$(FAMILY)" || { echo "FAMILY=<task-family-id> is required" >&2; exit 2; }
	uv run python apps/api/scripts/publish_family.py --family "$(FAMILY)" --manifest "$(if $(MANIFEST),$(MANIFEST),examples/assessments/mint-manifests/generator-smoke/manifest.yaml)" --base-url "$${AIW_API_BASE_URL:-http://127.0.0.1:8881}" $(if $(AIW_OPERATOR_TOKEN),,--bootstrap-token "$${AIW_BOOTSTRAP_TOKEN:-aiw-bootstrap-dev}" --tenant-id "$${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}")

batch-participants:
	@test -n "$(RUN)" || { echo "RUN=<assessment-run-id> is required" >&2; exit 2; }
	@test -n "$(FILE)" || { echo "FILE=<participants.csv> is required" >&2; exit 2; }
	uv run python apps/api/scripts/batch_participants.py --run "$(RUN)" --file "$(FILE)" --base-url "$${AIW_API_BASE_URL:-http://127.0.0.1:8881}" --bootstrap-token "$${AIW_BOOTSTRAP_TOKEN:-aiw-bootstrap-dev}" --tenant-id "$${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}" $(if $(DRY_RUN),--dry-run,)

generator-e2e-smoke:
	bash -c 'set -euo pipefail; API_DIR="apps/api"; API_BASE_OVERRIDE="$${AIW_API_BASE_URL:-}"; TENANT_ID_OVERRIDE="$${AIW_DEV_ORGANIZATION_ID:-}"; E="$$AIW_PLATFORM_OPERATOR_EMAILS"; P="$$AIW_PLATFORM_OPERATOR_PASSWORD"; if [[ -f "$$API_DIR/.env.local" ]]; then set -a; source "$$API_DIR/.env.local"; set +a; elif [[ -f "$$API_DIR/.env" ]]; then set -a; source "$$API_DIR/.env"; set +a; fi; export AIW_PLATFORM_OPERATOR_EMAILS="$$E" AIW_PLATFORM_OPERATOR_PASSWORD="$$P"; uv run python apps/api/scripts/assessment_run_smoke.py --base-url "$${API_BASE_OVERRIDE:-$${AIW_API_BASE_URL:-http://127.0.0.1:8881}}" --bootstrap-token "$${AIW_BOOTSTRAP_TOKEN:-$${AIW_AUTH_BOOTSTRAP_TOKEN:-aiw-bootstrap-dev}}" --tenant-id "$${TENANT_ID_OVERRIDE:-$${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}}" $(if $(SMOKE_OUT),--manifest-out $(SMOKE_OUT),)'

console-retirement-check:
	cd apps/app && npm run test:instant

demo-gate: demo-org-cleanup-check tenancy-gate tenancy-postgres-test
	uv run python apps/api/scripts/staging_smoke.py --base-url $${AIW_API_BASE_URL:-http://localhost:8000} --tenant-id $${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}
	uv run python apps/api/scripts/load_pilot.py --base-url $${AIW_API_BASE_URL:-http://localhost:8000} --tenant-id $${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo} --samples 240 --concurrency 8 --max-p95-ms 500
	uv run python apps/api/scripts/check_contract_governance.py
	uv run python apps/api/scripts/check_openapi_sync.py
	uv run python apps/api/scripts/check_frontend_contract_sync.py
	uv run python apps/api/scripts/check_api_examples.py
	uv run python apps/api/scripts/check_report_summary_consistency.py
	uv run python apps/api/scripts/check_export_schema.py
	uv run python apps/api/scripts/check_score_drift.py
	uv run python apps/api/scripts/check_memory_eval.py

candidate-workspace-demo-gate:
	uv run --extra dev pytest apps/api/tests/test_candidate_workspace_live_qa.py apps/api/tests/test_session_runtime_profiles.py -q
	cd apps/app && npm run test -- __tests__/app/candidate-proxy-auth.test.ts __tests__/app/session-start-route-handler.test.ts __tests__/app/session-page.test.tsx

qa-db-up:
	bash apps/api/scripts/qa_db_up.sh "$${QA_DATABASE_CONTAINER:-$(QA_DATABASE_CONTAINER)}" "$${QA_DATABASE_PORT:-$(QA_DATABASE_PORT)}"

qa-stack:
	bash apps/api/scripts/qa_stack.sh

.PHONY: e2e
e2e: export AIW_E2E_OPERATOR_EMAIL ?= ops-qa@cornell.edu
e2e: export AIW_E2E_OPERATOR_PASSWORD ?= local-ops-qa-password
e2e:
	@if [ -z "$${AIW_BOOTSTRAP_TOKEN:-}" ] && [ -f apps/api/.env.local ]; then \
		AIW_BOOTSTRAP_TOKEN="$$(bash -ec 'source apps/api/.env.local; printf "%s" "$${AIW_AUTH_BOOTSTRAP_TOKEN:-$${AIW_BOOTSTRAP_TOKEN:-}}"')" || exit $$?; \
		export AIW_BOOTSTRAP_TOKEN; \
	fi; \
	cd apps/app && npm run test:e2e

qa-stack-down:
	bash -c 'set -euo pipefail; if docker ps --format "{{.Names}}" | grep -qx "$${QA_DATABASE_CONTAINER:-$(QA_DATABASE_CONTAINER)}"; then docker stop "$${QA_DATABASE_CONTAINER:-$(QA_DATABASE_CONTAINER)}"; fi'

# Seeds the running qa-stack library for apps/app/tests/scenario-library.e2e.ts.
qa-library-fixture:
	AIW_API_BASE_URL="$${AIW_API_BASE_URL:-http://127.0.0.1:8881}" uv run python apps/api/scripts/qa_library_fixture.py --count "$(if $(COUNT),$(COUNT),3)"

candidate-workspace-live-qa:
	bash -c 'set -euo pipefail; API_DIR="apps/api"; APP_DIR="apps/app"; CALLER_AIW_API_BASE_URL="$${AIW_API_BASE_URL:-}"; CALLER_AIW_APP_BASE_URL="$${AIW_APP_BASE_URL:-}"; CALLER_AIW_DATABASE_URL="$${AIW_DATABASE_URL:-}"; CALLER_AIW_DATABASE_OWNER_URL="$${AIW_DATABASE_OWNER_URL:-}"; CALLER_AIW_DEV_ORGANIZATION_ID="$${AIW_DEV_ORGANIZATION_ID:-}"; if [[ -f "$$API_DIR/.env.local" ]]; then set -a; source "$$API_DIR/.env.local"; set +a; elif [[ -f "$$API_DIR/.env" ]]; then set -a; source "$$API_DIR/.env"; set +a; fi; if [[ -f "$$APP_DIR/.env.local" ]]; then set -a; source "$$APP_DIR/.env.local"; set +a; elif [[ -f "$$APP_DIR/.env" ]]; then set -a; source "$$APP_DIR/.env"; set +a; fi; export AIW_API_BASE_URL="$${CALLER_AIW_API_BASE_URL:-http://127.0.0.1:8881}"; export AIW_APP_BASE_URL="$${CALLER_AIW_APP_BASE_URL:-http://127.0.0.1:3024}"; if [[ -n "$$CALLER_AIW_DATABASE_URL" ]]; then export AIW_DATABASE_URL="$$CALLER_AIW_DATABASE_URL"; fi; if [[ -n "$$CALLER_AIW_DATABASE_OWNER_URL" ]]; then export AIW_DATABASE_OWNER_URL="$$CALLER_AIW_DATABASE_OWNER_URL"; fi; if [[ -n "$$CALLER_AIW_DEV_ORGANIZATION_ID" ]]; then export AIW_DEV_ORGANIZATION_ID="$$CALLER_AIW_DEV_ORGANIZATION_ID"; fi; uv run python apps/api/scripts/guard_postgres_migration_target.py; uv run python apps/api/scripts/check_audit_prev_hash_uniqueness.py; (cd "$$API_DIR" && uv run alembic -c alembic.ini upgrade head); uv run python apps/api/scripts/candidate_workspace_live_qa.py --mode "$(CANDIDATE_WORKSPACE_LIVE_QA_MODE)" --api-base-url "$$AIW_API_BASE_URL" --app-base-url "$$AIW_APP_BASE_URL" --tenant-id "$${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}" --candidate-id "$${AIW_DEV_CANDIDATE_USER_ID:-candidate_1}" --manifest-out "$${SMOKE_OUT:-output/candidate_workspace_live_qa/live_qa_manifest.json}" --screenshot-dir "$${SCREENSHOT_DIR:-output/candidate_workspace_live_qa/screens}"'

production-pilot-gate: runtime-role-check migration-head-check managed-provider-smoke generator-e2e-smoke console-retirement-check demo-gate audit-chain-check fairness-smoke-artifact-check evaluator-conformance-check assessment-calibration-sample-check rebrand-contract-check aws-template-check aws-deploy-preflight analytics-delivery-check
	@echo "production-pilot-gate: runtime-role-check, migration-head-check, managed-provider-smoke, generator-e2e-smoke, console-retirement-check, demo-gate, audit-chain-check, fairness-smoke-artifact-check, evaluator-conformance-check, assessment-calibration-sample-check, rebrand-contract-check, aws-template-check, aws-deploy-preflight, and analytics-delivery-check completed load_pilot.py and check_score_drift.py"
	uv run --extra dev python -m pytest apps/api/tests/test_litellm_provider.py apps/api/tests/test_provider_registry.py apps/api/tests/test_managed_provider_check.py apps/api/tests/test_assessment_runs.py apps/api/tests/test_admin_policies.py apps/api/tests/test_audit_integrity.py apps/api/tests/test_evidence_loops.py apps/api/tests/test_fairness_read_endpoints.py apps/api/tests/test_release_gates.py apps/api/tests/test_slo_probes.py apps/api/tests/test_validate_runtime_env.py apps/api/tests/test_aws_deploy_scaffold.py -q
	cd apps/app && npm run audit:prod
	cd apps/app && npm run test -- --run __tests__/lib/middleware.test.ts __tests__/lib/org-host.test.ts __tests__/app/org-host-routing.test.ts __tests__/app/employer-portal-branch.test.tsx
	uv run --extra dev python -m pytest
	cd apps/app && npm run test
	cd apps/app && npm run build

production-pilot-remote-gate:
	uv run python apps/api/scripts/aws_first_boot.py --remote-gate --env-file $${AWS_ENV_FILE:-deploy/aws/.env}

analytics-delivery-check:
	uv run python apps/api/scripts/ship_analytics_delivery.py --check-config --require-enabled

tenancy-gate:
	uv run python apps/api/scripts/check_tenant_coverage.py
	uv run python apps/api/scripts/check_no_cross_tenant_fks.py
	uv run python apps/api/scripts/check_analytics_schema.py

# Cleanup is a dry run. Pass TWO_TENANT_SMOKE_ARGS=--apply-cleanup to remove every org except AIW Demo.
two-tenant-smoke:
	AIW_API_BASE_URL=$${AIW_API_BASE_URL:-http://127.0.0.1:8881} \
	AIW_BOOTSTRAP_TOKEN=$${AIW_BOOTSTRAP_TOKEN:-aiw-bootstrap-dev} \
	AIW_APP_BASE_DOMAIN=$${AIW_APP_BASE_DOMAIN:-} \
	uv run python apps/api/scripts/two_tenant_frontend_smoke.py $(TWO_TENANT_SMOKE_ARGS)

.PHONY: db-scale-gate load-test-local
# Disposable containers; flags: deploy/aws/README.md, deploy/scale/README.md
db-scale-gate:
	@uv run --extra dev python apps/api/scripts/scale_gate.py plans $(SCALE_ARGS)

load-test-local:
	@uv run --extra dev python apps/api/scripts/scale_gate.py load $(SCALE_ARGS)
