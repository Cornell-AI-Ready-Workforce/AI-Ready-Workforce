"""CI-only exceptions shared by workflow drift tests and prepush output."""

# The local harness owns database locations, runtime roles, and their credentials.
LOCAL_DATABASE_ENV = frozenset({
    "AIW_DATABASE_URL", "AIW_DATABASE_OWNER_URL", "AIW_RUNTIME_ROLE", "AIW_RUNTIME_PASSWORD",
    "AIW_TEST_ADMIN_URL", "AIW_TENANCY_TEST_ADMIN_URL",
})
# Standalone Make recipes must keep these guards; the drift test checks their assignments.
RECIPE_ENV = {
    "backend": frozenset({"AIW_TEST_REQUIRE_DB", "OPENBLAS_NUM_THREADS"}),
    "tenancy": frozenset({"AIW_TENANCY_TEST_REQUIRE_DB"}),
    "scoring": frozenset(),
}

CI_ONLY = {
    "release-smoke": ("job:release-smoke",),
    "load check": ("step:release-smoke:Load gate",),
    "secret-scan over full history": ("workflow:secret-scan",),
    "actionlint": ("step:workflow-checks:Validate GitHub Actions workflows",),
    "runner setup and private-file removal": (
        "uv sync --frozen --extra dev",
        "git clean -fdX -- docs output outputs examples apps/api/tests/private apps/app/private-tests",
        "npm install --global npm@12.2.2", "npm ci", "bash .github/scripts/wait-postgres.sh",
    ),
    "pytest duration and verbosity reporting": ("--durations=25", "--durations-min=0.5", "-q", "-v"),
    "CI result aggregation": ("job:ci",),
}
