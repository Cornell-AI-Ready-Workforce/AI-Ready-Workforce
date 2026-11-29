"""Task-1-only scenarios (L499, L500): the vendor-onboarding-day binding,
its calculation slot, and a stub-transport smoke (S10 Goals 3 and 5)."""

import hashlib
import json
from uuid import UUID

import pytest
from binding_fixture import STUDY1_BINDING
from draft7_fixture import choice, issue, named
from rubric_fixture import pin_file
from test_engine_packet import A1, tables
from test_engine_score import RUBRIC, Stub, answers

from aiw_scoring.engine_facts import effective_sha256
from aiw_scoring.engine_packet import SessionRecords
from aiw_scoring.engine_score import score_session, session_dimension_order
from aiw_scoring.evidence_derivation import classify_gaps
from aiw_scoring.prompts import SLOT_LINE, facts_bytes, generate_prompts
from aiw_scoring.rating_packet import parse_packet
from aiw_scoring.rubric import DIMENSIONS, SCHEMAS, load_rubric
from aiw_scoring.scenario_binding import load_binding, load_package_binding

# Material ids, workspace paths and deliverable keys of the manifest (mint-manifests).
SCENARIOS = dict(
    vendor_onboarding_day=dict(
        primary=("request", "Email from Mara"),
        label="Request email",
        sources=dict(
            request="sources/Email from Mara",
            attendance="sources/Attendance and availability",
            programme="sources/Training sequence",
            access="sources/Access and training systems",
            services="sources/Supplier day service rates",
        ),
        deliverables=dict(onboarding_plan="plan", sponsor_email="email"),
        exclusions=["request"],
        gaps={},
        tail=b", the headcount and the cost formula.",
    ),
)
NAMES = list(SCENARIOS)
STUDY1_TAIL = b", the headcount and the cost formula."
# Text that only the dropped v2 keys hold: reviewer-key paths and the build record.
DROPPED = ("built_from", "facilitator_key", "reviewer_key", "mint-manifests", "minor_points")


def binding_path(name):
    return SCHEMAS / f"{name}-binding.json"


def sheet_path(name):
    return f"rating/{name}-facts-task1.json"


def facts(name):
    return json.loads(pin_file(sheet_path(name)).read_bytes())


@pytest.fixture(scope="module", params=NAMES)
def bound(request):
    binding = load_binding(binding_path(request.param))
    return request.param, binding, load_rubric(RUBRIC, binding=binding)


def test_each_binding_pins_the_written_facts_file(bound):
    name, binding, spec = bound
    spec_rows = binding.specification
    raw = pin_file(sheet_path(name)).read_bytes()
    (row,) = spec_rows["facts"]
    assert (row["task"], row["approved"]["file"]) == (1, sheet_path(name))
    assert row["approved"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert row["effective_sha256"] == effective_sha256(json.loads(raw))
    assert spec_rows["rubric_revision"] == "draft_13"
    # L492: the Study 1 draft 13 tiers.
    assert spec_rows["tier_source"] == load_binding(STUDY1_BINDING).specification["tier_source"]
    pins = {sheet_path(name): raw}
    package = f"src/aiw_research/schemas/rubrics/{name}-binding.json"
    assert load_package_binding(package, outside_pins=pins) == binding


def test_every_material_gap_resolves_to_a_gap_kind(bound):
    name, _, spec = bound
    (rule,) = spec.specification["derivation"]["gap_flags"]
    assert dict(rule["suffixes"]) == {"_format": "choice_gap", "_reason": "reason_gap"}
    assert classify_gaps(rule, facts(name)) == SCENARIOS[name]["gaps"]


def test_the_binding_list_is_the_dil_9_exclusion_list(bound):
    name, _, spec = bound
    rule = next(row for row in spec.specification["derivation"]["items"] if row["id"] == "dil_9")
    assert list(rule["exclude"]) == SCENARIOS[name]["exclusions"]


@pytest.mark.parametrize("active", [False, True])
def test_the_slot_line_names_the_scenario_fields(bound, active):
    name, _, spec = bound
    study1 = load_rubric(RUBRIC, binding=load_binding(STUDY1_BINDING))
    value = dict(task=1, must_not_share=[dict(id="x", markers=["x"])] if active else [])
    expected = generate_prompts(study1, value).instructions
    tail = SCENARIOS[name]["tail"]
    for dim, raw in generate_prompts(spec, value).instructions.items():
        (line,) = [row for row in raw.splitlines() if row.startswith(SLOT_LINE)]
        (old,) = [row for row in expected[dim].splitlines() if row.startswith(SLOT_LINE)]
        lead = tail.removeprefix(b", ").removesuffix(b".").replace(b" and ", b", ")
        assert tail in line or SLOT_LINE + lead + b", and, with ids," in line
        # Only the slot differs from Study 1; vendor-onboarding-day maps the Study 1 pair.
        swapped = line.replace(tail, STUDY1_TAIL).replace(
            SLOT_LINE + lead, SLOT_LINE + b"the headcount, the cost formula"
        )
        assert swapped == old
        assert raw.replace(line, swapped) == expected[dim]
        assert (line == old) == (name == "vendor_onboarding_day")


def session(name):
    """A synthetic Task 1 session with the scenario's source and deliverable ids."""
    own = SCENARIOS[name]
    material, label = own["primary"]
    plan = next(iter(own["deliverables"]))
    raw = json.dumps(tables(A1, "Draft the plan."))
    raw = raw.replace('"src"', json.dumps(material)).replace('"plan"', json.dumps(plan))
    raw = raw.replace('"sources/request.md"', json.dumps(own["sources"][material]))
    for number in range(4):
        raw = raw.replace(f'"r{number}"', f'"{UUID(int=0x100 + number)}"')
    rows = json.loads(raw)
    brief = rows["sessions"][0]["policy"]["cowork_brief"]
    brief["primary_source"] = dict(material_id=material, label=label)
    brief["deliverables"] = [dict(key=k, label=v) for k, v in own["deliverables"].items()]
    seed = rows["artifact_revisions"][0]
    for number, (source, path) in enumerate(own["sources"].items()):
        revision = dict(seed, metadata=dict(path=path, material_id=source))
        if source != material:
            rows["artifacts"].append(
                dict(session_id=A1, artifact_id=source, title=path, status="source")
            )
            revision.update(
                revision_id=str(UUID(int=0x200 + number)),
                artifact_id=source,
                content=f"Synthetic {source}",
            )
            rows["artifact_revisions"].append(revision)
        else:
            seed.update(revision)
    tables_ = ("events", "workspace_messages", "artifacts", "artifact_revisions", "changesets")
    return SessionRecords(A1, 1, "person-a", rows["sessions"], *(rows[t] for t in tables_), [])


def replies(value, basis):
    """test_engine_score answers on the scenario's choice, item and source ids."""
    rows = answers()
    item = value["things_that_matter"][0]["items"][0]["id"]
    rows["delegation"]["del_choices"] = [choice(id=value["open_choices"][0]["id"], decided=["M2"])]
    rows["discernment"]["dis_issues"] = [issue(item=item, raised="M1", closed="M2")]
    rows["diligence"]["dil_hand_edits"] = [dict(act="R3", effect="improves", tie=item)]
    rows["diligence"]["dil_general_checks"] = [dict(act="F2", basis=basis)]
    check = named(act="M1", reported="A3", closed="R3", item=item)
    rows["diligence"]["dil_named_checks"] = [dict(check, basis=basis)]
    return {dim: json.dumps(value) for dim, value in rows.items()}


def smoke(name, spec, basis):
    stub = Stub(replies(facts(name), basis))
    result = score_session(
        session(name),
        facts=facts(name),
        rubric=spec,
        scenario_id=name,
        transport=stub,
        model="synthetic-model",
        reasoning_effort="high",
        dimension_order=session_dimension_order(A1),
        sleep=lambda _delay: None,
        jitter="low",
        budget=None,
        control=None,
    )
    return result, stub


def dil_9(result):
    return next(row for row in result.cells["diligence"]["items"] if row["id"] == "dil_9")


@pytest.mark.parametrize("name", NAMES)
def test_a_stub_session_scores_four_levels_with_no_model_call(name):
    spec = load_rubric(RUBRIC, binding=load_binding(binding_path(name)))
    basis = next(iter(SCENARIOS[name]["sources"].keys() - set(SCENARIOS[name]["exclusions"])))
    result, stub = smoke(name, spec, basis)
    assert len(stub.bodies) == 4
    assert all(run.failure is None for run in result.runs.values())
    assert sorted(result.levels) == sorted(DIMENSIONS)
    assert None not in result.levels.values() and None not in result.cells.values()
    assert all(1 <= row["level"] <= 5 for row in result.levels.values())
    # Goal 4: the primary source renders in the packet brief, under the binding label (L518).
    material, _ = SCENARIOS[name]["primary"]
    path, label = SCENARIOS[name]["sources"][material], SCENARIOS[name]["label"]
    assert f"| {label} | {path} |" in result.packet.text
    assert f"### {label}: {path}" in result.packet.text
    assert "MISSING:" not in result.packet.text
    assert ("Request email" in result.packet.text) == (label == "Request email")
    parsed = parse_packet(result.packet.text)
    assert parsed["request_email"] == parsed["brief"]["email"]["title"] == path
    assert parsed["brief"]["email"]["body"] is not None
    shown = facts_bytes(spec, facts(name)).decode()
    sent = b"".join(stub.bodies).decode()
    assert json.dumps(shown)[1:-1] in sent
    assert not any(token in text for token in DROPPED for text in (shown, sent))
    assert dil_9(result)["status"] == "yes"


def test_the_vendor_request_email_does_not_count_for_dil_9():
    name = "vendor_onboarding_day"
    spec = load_rubric(RUBRIC, binding=load_binding(binding_path(name)))
    assert dil_9(smoke(name, spec, "request")[0])["status"] == "no"
