"""The offline export package uses the same six v3 pins as app admission."""

from aiw_scoring.score_versions_pins import package_draft15

from app.services.recovery_day_v3 import recovery_day_v3_pins


def test_refresh_package_pins_equal_app_v3_pins():
    assert package_draft15().pins == recovery_day_v3_pins()
