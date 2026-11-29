"""Captured base request hashes and the approved L630 request-byte contract."""

import hashlib

import pytest
from l630_fixture import acme_v8_unit, recovery_unit
from library_fixture import acme_unit
from unit_fixture import BINDING, RUBRIC, package_binding, recovery_day_files

from aiw_scoring.engine_score import check_facts, facts_overlay
from aiw_scoring.library import canonical
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric_schemas import wire_schema
from aiw_scoring.unit import compile_unit

# Captured from the engine before the L630 build edits; each digest covers the template, all four
# instruction hashes and all four canonical wire hashes. Both tasks matched.
BEFORE = {
    "package": ("1c62f0406ea1972835daa2d73c79040d3535ab411c7c07db3c56d90e417b2b9f",) * 2,
    "recovery_v1": ("1c62f0406ea1972835daa2d73c79040d3535ab411c7c07db3c56d90e417b2b9f",) * 2,
    "acme_ferry": (
        "7ecf5686aacf6ad8a09a7fb853fb2a95acac14d51bfecd83974f0b4e83a86148",
        "7f43aae224a827a8f1a5d53f68c3b4f1df0565fb70e426a2d11ddacfe60f44c8",
    ),
    "acme_v8": (
        "49b70605f29f357b82d7119c1c0f6bab712f23100138e5fac7c8a734bd7dea72",
        "a21f52730e9a93549770d88df7fb9b25f7b0d6a1627c77f0c01603c5c860bacf",
    ),
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def render(unit, task, shared=True):
    facts = check_facts(unit.rubric, task, unit.facts[task], facts_overlay(unit.binding))
    return generate_prompts(unit.rubric, facts if shared else dict(facts, must_not_share=[]))


@pytest.mark.parametrize("name", BEFORE)
@pytest.mark.parametrize("task", [1])
@pytest.mark.parametrize("shared", [False, True])
def test_frozen_requests_keep_base_bytes(name, task, shared):
    units = dict(package=package_binding,
                 recovery_v1=lambda: compile_unit(recovery_day_files(), RUBRIC, BINDING),
                 acme_ferry=acme_unit, acme_v8=acme_v8_unit)
    package = render(units[name](), task, shared)
    payload = dict(template=sha(package.template),
                   instructions={dim: sha(raw) for dim, raw in package.instructions.items()},
                   schemas={dim: sha(canonical(wire_schema(schema)))
                            for dim, schema in package.schemas.items()})
    assert sha(canonical(payload)) == BEFORE[name][shared]


@pytest.mark.parametrize("scenario", ["recovery", "acme"])
@pytest.mark.parametrize("task", [1])
@pytest.mark.parametrize("shared", [False, True])
def test_l630_changes_only_discernment_to_approved_arm(scenario, task, shared):
    if scenario == "recovery":
        old, new = compile_unit(recovery_day_files(), RUBRIC, BINDING), recovery_unit()
    else:
        old, new = acme_v8_unit(), acme_v8_unit("s2")
    before, after = render(old, task, shared), render(new, task, shared)
    expected, size = (("a741051a", 19726) if scenario == "recovery" else ("782c95b4", 19855))
    if shared or scenario == "recovery":
        assert sha(after.instructions["discernment"]).startswith(expected)
        assert len(after.instructions["discernment"]) == size
    assert len(after.instructions["discernment"]) == len(before.instructions["discernment"]) + 129
    assert sha(canonical(wire_schema(after.schemas["discernment"]))).startswith("14d8331a")
    assert before.template == after.template
    for dim in ("description", "delegation", "diligence"):
        assert before.instructions[dim] == after.instructions[dim]
        assert wire_schema(before.schemas[dim]) == wire_schema(after.schemas[dim])
