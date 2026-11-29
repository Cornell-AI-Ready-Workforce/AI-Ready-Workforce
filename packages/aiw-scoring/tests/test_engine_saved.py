"""Saved-run CLIs use invented evidence, receipts, and an independent level oracle."""

from aiw_scoring.engine_saved import encoded, persist
from aiw_scoring.hashes import digest


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = encoded(value)
    path.write_bytes(raw)
    return digest(raw)


def test_generated_cells_can_exceed_source_file_limit(tmp_path):
    path = tmp_path / "derived" / "synthetic-1" / "description.r1.json"
    raw = encoded({"items": [{"id": "des_1", "acts": [f"M{i}" for i in range(5000)]}]})
    assert len(raw) > 20_000
    persist({path: raw})
    assert path.read_bytes() == raw
