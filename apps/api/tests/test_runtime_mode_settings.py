from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.analytics_delivery_config import AnalyticsDeliveryConfig, AnalyticsDeliveryConfigError
from app.core.config import Settings
from app.core.runtime_guard import smoke_provider_refused
from app.core.runtime_mode import RuntimeMode, RuntimeModeConfigError
from app.services import dev_org_cleanup
from app.services.synthetic_staff_bootstrap import SyntheticStaffBootstrapConfig, SyntheticStaffBootstrapError
from scripts.run_steps_scripted import configure
from scripts.seed_internal_testing import require_non_production_environment
from scripts.validate_runtime_env import main


INVALID_SETTINGS = (
    ("AIW_RUNTIME_ENV", "prodution", "dev, development, staging, production, test"),
    ("AIW_RUNTIME_ENV", "prod", "dev, development, staging, production, test"),
    ("AIW_SYNTHETIC_STAGING", "1", "true or false"),
)


@pytest.mark.parametrize(("key", "value", "accepted"), INVALID_SETTINGS)
def test_settings_reject_invalid_runtime_mode_flags(monkeypatch, key, value, accepted):
    monkeypatch.setenv(key, value)

    with pytest.raises(ValidationError) as exc:
        Settings()

    assert key in str(exc.value)
    assert repr(value) in str(exc.value)
    assert accepted in str(exc.value)


@pytest.mark.parametrize(("key", "value", "accepted"), INVALID_SETTINGS)
def test_runtime_preflight_rejects_invalid_mode_flags(monkeypatch, capsys, key, value, accepted):
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "smoke")
    monkeypatch.setenv(key, value)

    assert main() == 1
    error = capsys.readouterr().err
    assert f"runtime-env: FAIL ({key} " in error
    assert repr(value) in error
    assert accepted in error


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "dev"),
        ("", "dev"),
        ("dev", "dev"),
        ("development", "development"),
        ("staging", "staging"),
        ("production", "production"),
        ("test", "test"),
    ],
)
def test_settings_load_each_runtime_mode(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("AIW_RUNTIME_ENV", raising=False)
    else:
        monkeypatch.setenv("AIW_RUNTIME_ENV", value)

    mode = Settings().runtime_env
    assert isinstance(mode, RuntimeMode)
    assert mode == expected


@pytest.mark.parametrize(("value", "expected"), [(None, False), ("", False), ("false", False), ("true", True)])
def test_settings_load_synthetic_staging(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("AIW_SYNTHETIC_STAGING", raising=False)
    else:
        monkeypatch.setenv("AIW_SYNTHETIC_STAGING", value)

    assert Settings().synthetic_staging is expected


def test_synthetic_staff_bootstrap_rejects_removed_production_alias():
    with pytest.raises(SyntheticStaffBootstrapError, match="AIW_RUNTIME_ENV .*'prod'"):
        SyntheticStaffBootstrapConfig.from_environ(
            {"AIW_RUNTIME_ENV": "prod", "AIW_SYNTHETIC_STAGING": "true", "AIW_BOOTSTRAP_AUTH_ENABLED": "false"}
        )


def test_seed_rejects_a_mode_only_its_old_allowlist_accepted():
    with pytest.raises(ValueError, match="AIW_RUNTIME_ENV .*'local'"):
        require_non_production_environment({"AIW_RUNTIME_ENV": "local"})


def test_scripted_steps_does_not_overwrite_an_invalid_mode(monkeypatch):
    monkeypatch.setenv("AIW_RUNTIME_ENV", "prodution")
    monkeypatch.setenv("AIW_DATABASE_URL", "postgresql+psycopg://aiw:aiw@localhost:5433/aiw")

    with pytest.raises(ValueError, match="AIW_RUNTIME_ENV .*'prodution'"):
        configure(False, load_env=False)


def test_analytics_delivery_config_rejects_invalid_runtime_mode():
    with pytest.raises(AnalyticsDeliveryConfigError, match="AIW_RUNTIME_ENV .*'prodution'"):
        AnalyticsDeliveryConfig.from_env({"AIW_RUNTIME_ENV": "prodution"})


def test_dev_org_cleanup_rejects_invalid_runtime_mode_before_listing_orgs(monkeypatch):
    settings = Settings(runtime_env=RuntimeMode.DEV, dev_portal_enabled=True)
    monkeypatch.setattr(dev_org_cleanup, "get_settings", lambda: settings)

    def unexpected_lookup(*, include_scenario_library):
        pytest.fail("cleanup listed organizations with an invalid runtime mode")

    monkeypatch.setattr(dev_org_cleanup, "list_organizations", unexpected_lookup)
    monkeypatch.setenv("AIW_RUNTIME_ENV", "prodution")

    with pytest.raises(RuntimeModeConfigError, match="AIW_RUNTIME_ENV .*'prodution'"):
        dev_org_cleanup.cleanup_dev_organizations(dry_run=True)


@pytest.mark.parametrize(("key", "value"), [("AIW_RUNTIME_ENV", "prodution"), ("AIW_SYNTHETIC_STAGING", "1")])
def test_smoke_provider_guard_rejects_invalid_mode_flags(monkeypatch, key, value):
    monkeypatch.setenv("AIW_RUNTIME_ENV", "production")
    monkeypatch.setenv("AIW_SYNTHETIC_STAGING", "false")
    monkeypatch.setenv("AIW_DEPLOY_TIER", "dedicated")
    monkeypatch.setenv(key, value)

    with pytest.raises(RuntimeModeConfigError, match=rf"{key} .*{value!r}"):
        smoke_provider_refused()
