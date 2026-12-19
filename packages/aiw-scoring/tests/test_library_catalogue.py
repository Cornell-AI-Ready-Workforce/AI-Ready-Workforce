"""Generated catalogue bytes, including stale and missing pages, are checked by the CLI."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aiw_scoring import library
from aiw_scoring.library import catalogue, load_entries, load_snapshot, snapshot_rubric

CATALOGUE = Path(__file__).resolve().parents[1] / "docs/library"


def test_committed_catalogue_matches_fresh_build():
    snapshot = load_snapshot("s2")
    expected = catalogue(load_entries(), snapshot, snapshot_rubric(snapshot))
    assert {p.name: p.read_bytes() for p in CATALOGUE.glob("*.md")} == expected
    assert library.main(["catalogue", "--snapshot", "s2", "--check"]) == 0
    fields = expected["des_3.md"].split(b"## Fields\n", 1)[1].split(b"## Judge text\n", 1)[0]
    assert b"| status | core |" in fields
    assert b'| passes | [{"lock":"L526","scenario":"recovery_day"' in fields


def test_check_fails_on_a_changed_catalogue(tmp_path):
    shutil.copytree(CATALOGUE / "s3", tmp_path / "catalogue")
    page = tmp_path / "catalogue/des_2.md"
    page.write_bytes(page.read_bytes() + b"x")
    result = subprocess.run(
        [sys.executable, "-m", "aiw_scoring.library", "catalogue", "--check",
         "--output", str(page.parent)], capture_output=True, text=True,
    )
    assert result.returncode == 1
    assert "library_catalogue_mismatch:des_2.md" in result.stderr


@pytest.mark.parametrize('mode', ['--write', '--check'])
def test_frozen_s1_catalogue_refuses_without_writes(tmp_path, capsys, mode):
    output = tmp_path / 'catalogue'
    output.mkdir()
    page = output / 'keep.md'
    page.write_bytes(b'unchanged\r\n')
    before = {path.name: path.read_bytes() for path in output.iterdir()}
    assert library.main(['catalogue', '--snapshot', 's1', mode, '--output', str(output)]) == 1
    assert capsys.readouterr() == ('', 'library_catalogue_snapshot_unsupported\n')
    assert {path.name: path.read_bytes() for path in output.iterdir()} == before


def test_s3_shares_one_discernment_block_and_keeps_entry_fields():
    from aiw_scoring.candidates_final import SIX_ITEMS
    from aiw_scoring.library import entry_pieces

    snapshot = load_snapshot('s3')
    entries = load_entries(snapshot=snapshot)
    spec = snapshot_rubric(snapshot)
    pages = catalogue(entries, snapshot, spec)
    assert {p.name: p.read_bytes() for p in (CATALOGUE / 's3').glob('*.md')} == pages
    assert all(len(raw) <= 20_000 for raw in pages.values())
    for key in SIX_ITEMS:
        assert b'[Judge text / Answer schema](discernment.md)' in pages[key + '.md']
        assert b'````text' not in pages[key + '.md']
        assert entries[key]['question'].encode() in pages[key + '.md']
        assert not any(name.startswith(key + '-') for name in pages)
    # Split fences add no bytes to the copied text or wire when rejoined.
    blocks = {b'text': [], b'json': []}
    shared = sorted((name for name in pages if name.startswith('discernment')),
                    key=lambda name: (name != 'discernment.md', name))
    for name in shared:
        kind = None
        for line in pages[name].splitlines(keepends=True):
            if line.startswith(b'````'):
                kind = None if kind else line.strip()[4:]
            elif kind is not None:
                blocks[kind].append(line)
    expected = b''.join(raw for _, _, raw in entry_pieces(entries['dis_1'], snapshot, spec))
    assert b''.join(blocks[b'text']) == expected + b'\n'
    from aiw_scoring.library_assembly import schemas

    assert json.loads(b''.join(blocks[b'json'])) == schemas(
        spec, {'must_not_share': [{}]}, rows=True)['discernment']
    assert library.main(['catalogue', '--check']) == 0
