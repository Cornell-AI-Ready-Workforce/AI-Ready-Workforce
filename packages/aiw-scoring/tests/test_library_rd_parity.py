"""Literal request SHA256 contracts captured before the library build."""

import hashlib
import json

import pytest
from library_fixture import FIXTURES, acme_unit, saved_acme
from unit_fixture import BINDING, RUBRIC, package_binding, recovery_day_files

from aiw_scoring.engine_request import build_messages, build_request
from aiw_scoring.engine_score import check_facts, facts_overlay
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric_schemas import wire_schema
from aiw_scoring.unit import compile_unit
from aiw_scoring.version_pins import unit_pins


@pytest.mark.parametrize("name", ["rd_package", "rd_bundle", "acme_ferry"])
def test_literal_request_bytes_and_six_pins(name):
    fixture = "rd" if name.startswith("rd_") else name
    expected = json.loads((FIXTURES / f"library_{fixture}_requests.json").read_bytes())
    unit = (package_binding() if name == "rd_package" else acme_unit() if name == "acme_ferry"
            else compile_unit(recovery_day_files(), RUBRIC, BINDING))
    assert unit_pins(unit) == expected["unit_pins"]
    for task in (1, 2):
        facts = check_facts(unit.rubric, task, unit.facts[task], facts_overlay(unit.binding))
        package = generate_prompts(unit.rubric, facts)
        for dimension, raw in package.instructions.items():
            row = expected[f"task{task}-{dimension}"]
            assert hashlib.sha256(raw).hexdigest() == row["instructions"]
            schema = wire_schema(package.schemas[dimension])
            canonical = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            assert hashlib.sha256(canonical.encode()).hexdigest() == row["schema_canonical"]
            messages = build_messages(unit.rubric, dimension, facts, "FIXED PROBE PACKET\n")
            body = build_request(unit.rubric, dimension, messages, facts=facts,
                                 model="probe", nonce="probe")
            assert hashlib.sha256(json.dumps(body).encode()).hexdigest() == row["request_body"]


def test_saved_acme_levels_statuses_and_cards(tmp_path):
    expected = {str(task): json.loads(
        (FIXTURES / f"library_acme_saved_task{task}.json").read_bytes()) for task in (1, 2)}
    assert saved_acme(tmp_path) == expected
