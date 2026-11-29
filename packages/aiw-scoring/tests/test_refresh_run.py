"""A Discernment-only rerun keeps source bytes and refuses a changed kept request before writing."""

import json

import pytest
from refresh_fixture import RUBRIC, SOURCE, prepare
from rerun_fixture import SESSIONS

from aiw_scoring.engine_rerun import RerunRefusal, plan_rerun
from aiw_scoring.engine_rerun_run import run_rerun
from aiw_scoring.score_versions_build import build
from aiw_scoring.score_versions_pins import package_draft13, package_draft15


def test_complete_dry_run_and_resume_preserve_kept_answers(tmp_path, monkeypatch):
    plan, stubs = prepare(tmp_path / 'inputs', monkeypatch)
    assert plan.k1['equal'] == 2
    assert len(plan.config['kept_requests']) == 2
    code, counts = run_rerun(plan, 'dryrun-refresh', stubs, dry_run=True,
                             output_root=tmp_path / 'outputs')
    assert code == 0 and counts['accepted'] == 2
    out = tmp_path / 'outputs/dryrun-refresh'
    for relative in plan.copies:
        assert (out / relative).read_bytes() == plan.copy_paths[relative].read_bytes()
    receipt = json.loads((out / 'scored/config.json').read_bytes())
    assert receipt['scorer'] == 'draft_15'
    for sid in plan.config['sessions']:
        cell = json.loads((out / 'scored/derived' / sid / 'discernment.r1.json').read_bytes())
        assert set(cell['item_statuses']) == {'dis_1','dis_2','dis_3','dis_4','dis_12','dis_14'}
    assert run_rerun(plan, 'dryrun-refresh', stubs, dry_run=True, resume=True,
                     output_root=tmp_path / 'outputs')[1]['skipped'] == 2


@pytest.mark.parametrize('dimension', ['description', 'delegation', 'diligence'])
def test_kept_request_mismatch_refuses_plan(tmp_path, monkeypatch, dimension):
    plan, _ = prepare(tmp_path, monkeypatch)
    path = plan.root / SOURCE / 'config.json'
    config = json.loads(path.read_bytes())
    config['sha256'][f'{dimension}_requests'] = {SESSIONS[0]: '0' * 64}
    path.write_text(json.dumps(config))
    with pytest.raises(RerunRefusal, match='^engine_rerun_kept_request_mismatch$'):
        plan_rerun(plan.root, SOURCE, RUBRIC, dimension='discernment')


def test_v3_export_label_and_dry_run_boundary(tmp_path, monkeypatch):

    plan, stubs = prepare(tmp_path / 'inputs', monkeypatch)
    run_rerun(plan, 'dryrun-refresh', stubs, dry_run=True, output_root=tmp_path / 'outputs')
    out = tmp_path / 'outputs/dryrun-refresh'
    # The cohort manifest is synthetic and uses the same packet pins.
    orders = {sid: ['delegation','description','discernment','diligence']
              for sid in plan.config['sessions']}
    from rerun_fixture import save_json

    save_json(tmp_path / 'manifest.json', dict(packet_dimension_order=dict(
        rule='reference_set.dimension_orders', seed=20261025, orders=orders),
        input_sha256={f'packets/{sid}/packet.md': plan.config['sha256']['packets'][sid]['packet.md']
                      for sid in plan.config['sessions']}))
    args = dict(order_rule='cohort_rotation', manifest=tmp_path / 'manifest.json',
                engine_sha='1234567', family_ids=['family-synthetic'], package=package_draft15(),
                version_label='recovery_day_v3')
    from aiw_scoring.score_versions_chunks import ScoreVersionRefusal

    with pytest.raises(ScoreVersionRefusal, match='^score_versions_run_not_real$'):
        build(out / 'scored', out.parent, **args)
    chunks = build(out / 'scored', out.parent, **args, dry_run=True)
    assert chunks[0]['version_label'] == 'recovery_day_v3'
    assert chunks[0]['format'] == 'aiw-score-versions-dry-run/1'
    with pytest.raises(ScoreVersionRefusal, match='^score_versions_version_label_mismatch$'):
        build(out / 'scored', out.parent, **{**args, 'package': package_draft13(),
                                           'version_label': 'recovery_day_v1'})


def test_candidates_frame_is_part_of_k1(tmp_path, monkeypatch):
    from aiw_scoring import engine_rerun

    plan, _ = prepare(tmp_path, monkeypatch)
    original = engine_rerun.build_messages

    def changed(spec, dim, facts, packet):
        messages = original(spec, dim, facts, packet)
        if dim == 'discernment':
            messages[0]['content'] = messages[0]['content'].replace('<candidates>', '<candidateX>')
        return messages

    monkeypatch.setattr(engine_rerun, 'build_messages', changed)
    with pytest.raises(RerunRefusal, match='^engine_rerun_k1_packet_mismatch$'):
        plan_rerun(plan.root, SOURCE, RUBRIC, dimension='discernment')


def test_disjoint_sources_form_one_ordered_plan_and_overlap_refuses(tmp_path, monkeypatch):
    import shutil

    from aiw_scoring.engine_rerun_sources import plan_sources

    root = tmp_path / 'inputs'
    prepare(root, monkeypatch)
    second = tmp_path / 'second'
    shutil.copytree(root, second)
    for folder, sid in zip((root, second), SESSIONS[:2], strict=True):
        path = folder / SOURCE / 'config.json'
        config = json.loads(path.read_bytes())
        config['sessions'] = [sid]
        path.write_text(json.dumps(config))
    plan = plan_sources(root, SOURCE, RUBRIC, dimension='discernment', packets=root / 'packets',
                        sessions=list(reversed(SESSIONS[:2])),
                        additional=[second / SOURCE / 'config.json'])
    assert plan.config['sessions'] == list(reversed(SESSIONS[:2]))
    assert plan.k1['equal'] == 2 and len(plan.config['source_runs']) == 2
    assert len(plan.copies) == 12
    with pytest.raises(RerunRefusal, match='^engine_rerun_sources_overlap$'):
        plan_sources(root, SOURCE, RUBRIC, dimension='discernment',
                     additional=[root / SOURCE / 'config.json'])


def test_plan_only_and_dry_cli_never_read_credentials(tmp_path, monkeypatch, capsys):
    import importlib

    plan, _ = prepare(tmp_path / 'inputs', monkeypatch)
    script = importlib.import_module('engine_rerun_description')

    def forbidden(*args, **kwargs):
        pytest.fail('network or credential access')

    for name in ('credentials', 'preflight', 'LiteLLMTransport'):
        monkeypatch.setattr(script, name, forbidden)
    monkeypatch.setattr('urllib.request.urlopen', forbidden)
    args = ['--runs-root', str(plan.root), '--source-run', SOURCE, '--rubric', str(RUBRIC),
            '--dimension', 'discernment', '--run-name', 'dryrun-refresh',
            '--output-root', str(tmp_path / 'outputs')]
    assert script.main([*args, '--plan-only']) == 0
    assert not (tmp_path / 'outputs').exists()
    assert script.main([*args, '--dry-run', '--stub-answers', str(plan.root / 'stubs')]) == 0
    resumed = [*args, '--dry-run', '--stub-answers', str(plan.root / 'stubs'), '--resume']
    assert script.main(resumed) == 0
    assert 'stub' not in capsys.readouterr().out


def test_draft13_run_cannot_build_under_v3(tmp_path, monkeypatch):
    from score_versions_fixture import scored

    from aiw_scoring.score_versions_chunks import ScoreVersionRefusal

    root, saved, _ = scored(tmp_path, monkeypatch)
    with pytest.raises(ScoreVersionRefusal, match='^score_versions_version_label_mismatch$'):
        build(saved, root, order_rule='hash', manifest=None, engine_sha='1234567',
              family_ids=['synthetic-family'], package=package_draft15(),
              version_label='recovery_day_v3')
