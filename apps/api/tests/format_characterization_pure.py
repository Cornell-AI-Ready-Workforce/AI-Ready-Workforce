"""Use with --noconftest -p format_characterization_pure for offline pure tests."""

import importlib
import os

import pytest


os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
# Reuse the existing harness environment setup without registering its database hooks.
importlib.import_module("conftest")


def pytest_collection_modifyitems(items):
    for item in items:
        if item.get_closest_marker("postgres"):
            item.add_marker(pytest.mark.skip(reason="PostgreSQL test: run with the standard repository conftest"))
