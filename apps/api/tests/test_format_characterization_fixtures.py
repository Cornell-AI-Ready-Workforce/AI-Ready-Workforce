"""Keep golden fixtures readable by reviewers and secret scanners."""

import json

from format_characterization_helpers import ROOT, encoded


def test_golden_fixtures_are_readable():
    assert not list(ROOT.rglob("*.gz"))
    for path in ROOT.rglob("*.json"):
        assert path.read_bytes() == encoded(json.loads(path.read_bytes())), str(path)
