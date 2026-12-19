"""build_recovery_day_unit writes the Recovery Day unit that aiw_ops pushes, with the package pins (L537)."""
import pytest
import yaml
from aiw_scoring.engine_api import compile_unit, unit_pins, unit_sha256, version_pins

from scripts import aiw_ops  # noqa: F401  (puts aiw_ops_lib on sys.path)
from scripts import build_recovery_day_unit as build
from aiw_ops_lib import scoring_folder


def _read_mapping(path, required):
    return yaml.safe_load(path.read_text(encoding='utf-8'))


def test_the_folder_reads_back_as_a_unit_with_the_package_pins(tmp_path, capsys):
    (tmp_path / 'manifest.yaml').write_text('name: Recovery Day\n', encoding='utf-8')
    build.main([str(tmp_path), '--version-label', 'recovery_day_v1'])
    unit = scoring_folder.read(tmp_path, _read_mapping, ('materials', 'publish.yaml'))
    assert unit['version_label'] == 'recovery_day_v1'
    # The pins cover the rubric, binding and facts sheet bytes, so equal pins mean equal bytes.
    assert unit_pins(compile_unit(unit['files'], unit['rubric'], unit['binding'])) == version_pins()
    assert capsys.readouterr().out == unit_sha256(unit) + '\n'


def test_the_script_refuses_package_bytes_whose_pins_differ_and_writes_nothing(tmp_path, monkeypatch):
    (tmp_path / 'manifest.yaml').write_text('name: Recovery Day\n', encoding='utf-8')
    pins = build.RECOVERY_DAY_PINS[build.LABEL]()
    monkeypatch.setitem(build.RECOVERY_DAY_PINS, build.LABEL,
                        lambda: {**pins, next(iter(pins)): '0' * 64})
    with pytest.raises(SystemExit, match='recovery_day_unit_pins_mismatch'):
        build.main([str(tmp_path)])
    assert [path.name for path in tmp_path.rglob('*')] == ['manifest.yaml']


@pytest.mark.parametrize(('manifest', 'code'), [
    (True, 'recovery_day_unit_scoring_folder_exists'),
    (False, 'recovery_day_unit_bundle_folder_required'),
])
def test_the_script_refuses_a_folder_that_is_not_a_bundle_without_a_unit(tmp_path, manifest, code):
    # A unit written over an old scoring/ folder would keep its stale files as extra pins.
    if manifest:
        (tmp_path / 'manifest.yaml').write_text('name: Recovery Day\n', encoding='utf-8')
        (tmp_path / 'scoring').mkdir()
        (tmp_path / 'scoring' / 'unit.yaml').write_text('version_label: old_v1\n', encoding='utf-8')
    before = sorted(path.relative_to(tmp_path) for path in tmp_path.rglob('*'))
    with pytest.raises(SystemExit, match=code):
        build.main([str(tmp_path)])
    assert sorted(path.relative_to(tmp_path) for path in tmp_path.rglob('*')) == before



def test_v2_folder_compiles_and_moves_only_two_pins(tmp_path, capsys):
    (tmp_path / 'manifest.yaml').write_text('name: Recovery Day\n', encoding='utf-8')
    build.main([str(tmp_path), '--version-label', 'recovery_day_v2'])
    unit = scoring_folder.read(tmp_path, _read_mapping, ('materials', 'publish.yaml'))
    assert unit['version_label'] == 'recovery_day_v2'
    assert unit['rubric'] == 'scenario/study1-draft13-l630.json'
    pins = unit_pins(compile_unit(unit['files'], unit['rubric'], unit['binding']))
    assert pins['rubric_sha256'].startswith('eb078af3')
    assert pins['prompt_sha256'].startswith('85fd4f8f')
    assert {key for key in pins if pins[key] != version_pins()[key]} == {'rubric_sha256', 'prompt_sha256'}
    assert capsys.readouterr().out == unit_sha256(unit) + '\n'



def test_function_refuses_an_unknown_version_label():
    with pytest.raises(SystemExit, match='^recovery_day_unit_label_invalid$'):
        build.recovery_day_unit('recovery_day_unknown')


def test_default_builder_repins_an_existing_study1_reference_only(tmp_path):
    from scenario_bundle_fixtures import SMOKE

    manifest = tmp_path / "manifest.yaml"
    current = (SMOKE.parent / "ai-fluency-recovery-day-v3" / "manifest.yaml").read_bytes()
    v3 = build.RECOVERY_DAY_PINS["recovery_day_v3"]()
    previous = current.replace(v3["binding_sha256"].encode(), version_pins()["binding_sha256"].encode())
    assert previous != current
    manifest.write_bytes(previous)
    build.main([str(tmp_path)])
    assert manifest.read_bytes() == current


def test_builder_refuses_an_unrelated_manifest_before_writing(tmp_path):
    from scenario_bundle_fixtures import SMOKE

    manifest = tmp_path / "manifest.yaml"
    original = (SMOKE / "manifest.yaml").read_bytes()
    manifest.write_bytes(original)
    with pytest.raises(SystemExit, match="recovery_day_unit_binding_mismatch"):
        build.main([str(tmp_path)])
    assert manifest.read_bytes() == original
    assert not (tmp_path / "scoring").exists()
