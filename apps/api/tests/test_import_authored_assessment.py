"""The operator must review the same library draft that is published."""
import shutil
from unittest.mock import Mock
from uuid import uuid4

import pytest
import yaml

from scenario_bundle_fixtures import SMOKE
from scripts.import_authored_assessment import authored_bundle, import_authored_assessment, publish_authored_assessment


def test_import_refuses_missing_scoring_before_registration(tmp_path):
    folder = tmp_path / 'support'
    shutil.copytree(SMOKE, folder, ignore=shutil.ignore_patterns('scoring'))
    with pytest.raises(ValueError, match='scoring_unit_required'):
        import_authored_assessment(None, folder / 'manifest.yaml', available_to='all', slug=None)


def test_import_rejects_model_manifest(tmp_path):
    folder = tmp_path / 'support'
    shutil.copytree(SMOKE, folder)
    path = folder / 'manifest.yaml'
    manifest = yaml.safe_load(path.read_text())
    manifest['generation_mode'] = 'model'
    path.write_text(yaml.safe_dump(manifest))
    with pytest.raises(ValueError, match='requires generation_mode: authored'):
        authored_bundle(path)


def test_publish_rejects_changed_content_before_push():
    ops = Mock()
    ops.get.return_value = {'bundle': {'publish': None}, 'digest': 'different', 'version': 1}
    with pytest.raises(ValueError, match='differs from the library draft'):
        publish_authored_assessment(ops, SMOKE / 'manifest.yaml', uuid4())
    ops.request.assert_not_called()


def test_publish_requires_a_template(tmp_path):
    folder = tmp_path / 'support'
    shutil.copytree(SMOKE, folder, ignore=shutil.ignore_patterns('publish.yaml'))
    with pytest.raises(ValueError, match='publication template is missing'):
        publish_authored_assessment(None, folder / 'manifest.yaml', uuid4())
