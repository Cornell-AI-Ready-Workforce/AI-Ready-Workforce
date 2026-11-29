import json
import re
import socket

import pytest
import yaml


SCRATCH_PURPOSES = {'candidate_workspace_assistant_turn', 'research_segments'}


def test_prompt_capture_from_an_archive_requires_a_revision(tmp_path, monkeypatch, capsys, pilot_pack, offline_scratch):
    from scripts import dump_agent_prompts as dump

    monkeypatch.setattr(dump, "ROOT", tmp_path)
    monkeypatch.delenv("AIW_GIT_SHA", raising=False)
    out = tmp_path / "prompts"
    argv = ["--pack", str(pilot_pack), "--out", str(out)]
    assert dump.main(argv) == 1
    assert "AIW_GIT_SHA" in capsys.readouterr().out
    assert not out.exists()

    monkeypatch.setenv("AIW_GIT_SHA", "a" * 40)
    # The deliberately offline fixture omits the database-backed capture.
    assert dump.main(argv) == 1
    assert json.loads((out / "index.json").read_text())["code_sha"] == "a" * 40


@pytest.fixture
def offline_scratch(monkeypatch):
    from scripts import dump_agent_prompts as dump

    def unavailable(pack):
        raise dump.NotReproduced('scratch database disabled for offline test')
    monkeypatch.setattr(dump, 'run_scratch_capture', unavailable)


@pytest.fixture
def pilot_pack(tmp_path):
    from scripts.dump_agent_prompts import ROOT

    pack = tmp_path / 'pack'
    pack.mkdir()
    # Reuse the repository's smallest seedable pack with the pilot assistant persona.
    manifest = yaml.safe_load((ROOT / 'examples/assessments/mint-manifests/generator-smoke/manifest.yaml').read_text())
    manifest['flow_config'] = dict(manifest.get('flow_config') or {}, assistant_persona='generic_v3')
    (pack / 'manifest.yaml').write_text(yaml.safe_dump(manifest))
    return pack


def test_offline_dump_renders_kept_agents_without_network_or_credentials(pilot_pack, tmp_path, monkeypatch, offline_scratch):
    from sqlalchemy.engine import Engine
    from app.providers.litellm_provider import AUDIO_TRANSCRIPTION_INSTRUCTION
    from scripts import dump_agent_prompts as dump

    def forbidden(*args, **kwargs):
        pytest.fail('dump attempted network or database access')

    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    monkeypatch.setattr(Engine, 'connect', forbidden)
    capture_request = dump.CaptureProvider.capture
    credentials = dict(api_key='dump-test-secret-key', api_base='https://dump-test-secret-base.invalid',
        headers={'Authorization': 'dump-test-secret-header'})
    def capture_with_credentials(self, **request):
        return capture_request(self, **{**request, **credentials})
    monkeypatch.setattr(dump.CaptureProvider, 'capture', capture_with_credentials)
    out = tmp_path / 'prompts'
    assert dump.main(['--pack', str(pilot_pack), '--out', str(out)]) == 1
    index = json.loads((out / 'index.json').read_text())
    assert set(index['purposes']) == SCRATCH_PURPOSES | {'workspace_dictation'}
    assert index['live_calls'] == 0 and index['purpose_count'] == 1
    assert index['status'] == 'not reproduced'
    assert index['database_name'] is None and not index['database_dropped'] and index['turn_1_oracle'] is None
    assert index['request_aliases']['oral_response_transcription'] == 'workspace_dictation'
    for purpose in SCRATCH_PURPOSES:
        assert index['purposes'][purpose] == dict(status='not reproduced', reason='scratch database disabled for offline test')
        assert not (out / f'{purpose}.md').exists()
    dictation = index['purposes']['workspace_dictation']
    assert dictation['status'] == 'reproduced'
    assert not dictation['calls'][0]['system_message_present']
    text = (out / dictation['file']).read_text()
    assert AUDIO_TRANSCRIPTION_INSTRUCTION in text
    assert (out / dictation['file']).stat().st_size == dictation['bytes']
    for path in out.iterdir():
        rendered = path.read_text()
        for value in (credentials['api_key'], credentials['api_base'], credentials['headers']['Authorization']):
            assert value not in rendered, f'transport credential leaked into {path.name}'
    assert not list(tmp_path.glob('.prompts-*'))


def test_non_pilot_pack_is_refused(pilot_pack, tmp_path, capsys):
    from scripts import dump_agent_prompts as dump

    manifest = yaml.safe_load((pilot_pack / 'manifest.yaml').read_text())
    manifest['flow_config']['assistant_persona'] = 'legacy'
    (pilot_pack / 'manifest.yaml').write_text(yaml.safe_dump(manifest))
    out = tmp_path / 'prompts'
    assert dump.main(['--pack', str(pilot_pack), '--out', str(out)]) == 1
    assert capsys.readouterr().out.strip() == 'dump failed pilot_family_required'
    assert not out.exists()


def test_missing_input_leaves_no_partial_folder(pilot_pack, tmp_path, capsys):
    from scripts import dump_agent_prompts as dump

    (pilot_pack / 'manifest.yaml').unlink()
    out = tmp_path / 'prompts'
    assert dump.main(['--pack', str(pilot_pack), '--out', str(out)]) == 1
    assert capsys.readouterr().out.strip() == 'dump failed missing_input'
    assert not out.exists()
    assert not list(tmp_path.glob('.prompts-*'))


def test_scratch_guard_rejects_external_sockets_and_other_databases():
    from sqlalchemy import create_engine
    from scripts.dump_agent_prompts import SCRATCH_DATABASE, local_database_only

    assert re.fullmatch(r'aiw_ws22_prompts_\d+', SCRATCH_DATABASE)
    with local_database_only(), socket.socket() as sock:
        for address in [('example.test', 443), ('127.0.0.1', 5432), ('::1', 5433)]:
            with pytest.raises(RuntimeError, match='nonlocal_connection_forbidden'):
                sock.connect(address)
        for database in ('aiw', 'aiw_ws22_scripted', 'aiw_ws22_prompts', 'aiw_ws22_prompts_0'):
            engine = create_engine(f'postgresql+psycopg://unused:unused@localhost:5433/{database}')
            try:
                with pytest.raises(RuntimeError, match='database_outside_scratch_forbidden'):
                    engine.connect()
            finally:
                engine.dispose()
