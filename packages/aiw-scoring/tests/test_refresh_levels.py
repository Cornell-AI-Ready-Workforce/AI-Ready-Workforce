"""CSV updates preserve untouched physical records and refuse incomplete or changed cohorts."""

import csv
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from refresh_fixture import prepare
from rerun_fixture import SESSIONS

from aiw_scoring.engine_rerun_run import run_rerun
from aiw_scoring.hashes import digest
from aiw_scoring.refresh_levels import LevelsRefusal, records, refresh_levels
from aiw_scoring.rubric import DIMENSIONS


@pytest.fixture(scope='module')
def saved(tmp_path_factory):
    root = tmp_path_factory.mktemp('refresh-levels')
    with pytest.MonkeyPatch.context() as patch:
        plan, stubs = prepare(root / 'inputs', patch)
        # Synthetic responses exercise both receipt shapes without any network call.
        assert run_rerun(plan, 'refresh-levels', stubs, dry_run=False,
                         base_url_sha256=digest(b'synthetic-route'),
                         output_root=root / 'outputs')[0] == 0
        assert run_rerun(plan, 'dryrun-refresh', stubs, dry_run=True,
                         output_root=root / 'outputs')[0] == 0
    return {False: root / 'outputs/refresh-levels', True: root / 'outputs/dryrun-refresh'}


@pytest.fixture
def sample(saved, tmp_path):
    shutil.copytree(saved[False], tmp_path / 'run')
    run = tmp_path / 'run/scored'
    stream = io.StringIO(newline='')
    writer = csv.writer(stream, lineterminator='\r\n', quoting=csv.QUOTE_ALL)
    writer.writerow(['session_id','person_id','task','dimension','draft13','lower_bound',
                     'live','feedback_condition'])
    for task, sid in enumerate(SESSIONS[:2], 1):
        for dim in DIMENSIONS:
            cell = json.loads((run / 'derived' / sid / f'{dim}.r1.json').read_bytes())
            writer.writerow([sid, 'synthetic-person', task, dim,
                             5 if dim == 'discernment' else cell['level'],
                             'true' if dim == 'discernment' else str(cell['lower_bound']).lower(),
                             3, 'synthetic,\ncontrol'])
    source = tmp_path / 'input.csv'
    source.write_bytes(stream.getvalue().encode())
    return source, run, tmp_path / 'output.csv'


@pytest.mark.parametrize('quoted_header', [False, True])
def test_only_discernment_rows_change_with_order_and_other_row_bytes_preserved(
        sample, quoted_header):
    source, run, out = sample
    if not quoted_header:
        raw = source.read_bytes()
        header = records(raw)[0][1]
        source.write_bytes(header.replace(b'"', b'') + raw[len(header):])
    result = refresh_levels(source, run, out, level_column='level')
    assert (result['rows'], result['changed']) == (8, 2)
    assert result['old_by_new'][4][0] == 2
    before, after = records(source.read_bytes()), records(out.read_bytes())
    assert after[0][0] == ['session_id','person_id','task','dimension','level','lower_bound',
                           'live','feedback_condition']
    assert after[0][1] == before[0][1].replace(b'draft13', b'level')
    for (a, raw_a), (b, raw_b) in zip(before[1:], after[1:], strict=True):
        assert a[:4] == b[:4] and a[6:] == b[6:]
        if a[3] != 'discernment':
            assert raw_a == raw_b
        else:
            assert b[4:6] == ['1', 'false']
    metadata = json.loads(out.with_suffix('.csv.receipt.json').read_bytes())
    assert metadata['pins']['rubric_sha256'] and metadata['engine_sha']
    assert metadata['level_column'] == 'level'


@pytest.mark.parametrize('change,code', [
    ('missing_result', 'refresh_levels_discernment_missing'),
    ('missing_session', 'refresh_levels_discernment_missing'),
    ('extra_session', 'refresh_levels_extra_session'),
    ('kept_changed', 'refresh_levels_kept_row_changed'),
    ('existing', 'refresh_levels_output_exists'),
    ('dry_run', 'refresh_levels_run_not_real'),
    ('missing_mode', 'refresh_levels_run_not_real'),
    ('non_boolean_mode', 'refresh_levels_run_not_real'),
    ('invalid_column', 'refresh_levels_column_invalid'),
    ('column_conflict', 'refresh_levels_column_conflict'),
])
def test_bad_inputs_refuse_before_writes(sample, saved, tmp_path, change, code):
    source, run, out = sample
    level_column = 'level'
    if change == 'missing_result':
        (run / 'derived' / SESSIONS[0] / 'discernment.r1.json').unlink()
    elif change in ('missing_session', 'extra_session'):
        path = run / 'config.json'
        value = json.loads(path.read_bytes())
        if change == 'missing_session':
            value['sessions'].pop()
        else:
            value['sessions'].append(SESSIONS[2])
        path.write_text(json.dumps(value))
    elif change == 'kept_changed':
        values = list(csv.reader(io.StringIO(source.read_text())))
        values[1][4] = '5' if values[1][4] != '5' else '1'
        stream = io.StringIO(newline='')
        csv.writer(stream).writerows(values)
        source.write_bytes(stream.getvalue().encode())
    elif change == 'dry_run':
        shutil.copytree(saved[True], tmp_path / 'dry-run')
        run = tmp_path / 'dry-run/scored'
    elif change in ('missing_mode', 'non_boolean_mode'):
        path = run.parent / 'config.json'
        config = json.loads(path.read_bytes())
        if change == 'missing_mode':
            config.pop('dry_run')
        else:
            config['dry_run'] = 0
        raw = json.dumps(config).encode()
        path.write_bytes(raw)
        receipt = json.loads((run / 'config.json').read_bytes())
        receipt['source_config_sha256'] = digest(raw)
        (run / 'config.json').write_text(json.dumps(receipt))
    elif change in ('invalid_column', 'column_conflict'):
        level_column = 'Level-invalid' if change == 'invalid_column' else 'lower_bound'
    else:
        out.write_bytes(b'keep')
    with pytest.raises(LevelsRefusal, match=f'^{code}$'):
        refresh_levels(source, run, out, level_column=level_column)
    assert not out.exists() or out.read_bytes() == b'keep'
    assert not out.with_suffix('.csv.receipt.json').exists()


def test_cli_requires_output_column_and_changes_only_its_header_cell(sample):
    source, run, out = sample
    # An earlier header contains the input column name as a substring; it must stay intact.
    source.write_bytes(source.read_bytes().replace(b'"person_id"', b'"draft13_person_id"'))
    script = Path(__file__).parents[1] / 'scripts/refresh_levels.py'
    args = [sys.executable, str(script), '--input', str(source),
            '--run', str(run), '--out', str(out)]
    missing = subprocess.run(args, capture_output=True, text=True)
    assert missing.returncode == 2
    assert json.loads(missing.stdout) == dict(refusal='refresh_levels_arguments_invalid')
    assert not out.exists() and not out.with_suffix('.csv.receipt.json').exists()
    result = subprocess.run([*args, '--level-column', 'level'], capture_output=True, text=True)
    assert result.returncode == 0
    assert json.loads(result.stdout)['rows'] == 8
    before, after = records(source.read_bytes()), records(out.read_bytes())
    assert after[0][1] == before[0][1].replace(b'"draft13"', b'"level"')
    assert [raw for values, raw in after[1:] if values[3] != 'discernment'] == [
        raw for values, raw in before[1:] if values[3] != 'discernment']
