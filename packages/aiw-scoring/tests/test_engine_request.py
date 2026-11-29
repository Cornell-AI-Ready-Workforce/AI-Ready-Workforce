"""S3 (K3, K4): engine messages, schemas and request bodies equal legacy on synthetic inputs."""

import io
import json
import os
from pathlib import Path
from unittest import mock

import pytest
from draft7_run_fixture import TEXT
from item21_fixture import before_item_21, schema_before_item_21, without_item_21
from test_engine_packet import LABEL

from aiw_scoring.engine_request import build_messages, build_request
from aiw_scoring.rubric import DIMENSIONS, SCHEMAS, RubricError, load_rubric
from aiw_scoring.step_library_v6 import load_prompts
from aiw_scoring.step_prompts_v6 import BASELINE, study1_facts
from aiw_scoring.step_schema import wire_schema

RUBRIC = SCHEMAS / "study1-draft13.json"
SESSIONS = {
    "00000000-0000-4000-8000-0000000000a1": 1,
    "00000000-0000-4000-8000-0000000000a2": 2,
}
# Placeholder tokens inside inputs prove the single substitution pass.
PACKET = TEXT.replace(
    "Draft a synthetic flyer.", "Draft a synthetic flyer {{PACKET}} {{FACTS_SHEET}} café."
)
CONDITIONAL = [dict(id="synthetic", markers=["synthetic"])]
SENTINEL = "Synthetic private input 7f3a"


def facts_for(task, must_not_share=None):
    """Study 1 overlay fields stay absent, so the approved overlay fills them."""
    item = dict(condition="Synthetic condition", deliverable="Flyer", sources=["src"])
    extra = {} if must_not_share is None else dict(must_not_share=must_not_share)
    return dict(
        # The facts sheet names the packet facts label (S8 item 9).
        version=LABEL,
        task=task,
        scenario="Synthetic scenario {{DIMENSION_INSTRUCTIONS}}",
        open_choices=[dict(id="c1", name="Synthetic choice", note="")],
        things_that_matter=[
            dict(
                group="Synthetic group",
                items=[
                    dict(item, id=f"t{task}_lunch_format"),
                    dict(item, id=f"t{task}_lunch_reason"),
                    dict(item, id="T1"),
                ],
            )
        ],
        requirements=[dict(id="req", text="Synthetic requirement")],
        sources=[dict(id="src", title="Synthetic source", holds="Synthetic holding")],
        headcount=7,
        cost_formula="7 x 3",
        notes="Synthetic note ü",
        **extra,
    )


def effective(task, must_not_share=None):
    """The builders take facts with the task overlay applied, as legacy prepare does."""
    return study1_facts(facts_for(task, must_not_share))


@pytest.fixture(scope="module")
def spec():
    return load_rubric(RUBRIC)


@pytest.fixture(scope="module")
def older(tmp_path_factory):
    """The S12 rubric without the L523 contract: the draft 11 legacy request bytes."""
    return load_rubric(without_item_21(tmp_path_factory.mktemp("s12")))


def test_wire_schema_follows_facts_like_the_legacy_library(older):
    spec = older
    plain = effective(1)
    conditional = effective(1, CONDITIONAL)
    _, legacy, _ = load_prompts(BASELINE, facts=conditional)

    def schema(dim, facts):
        body = build_request(spec, dim, [], facts=facts, model="m", nonce="n")
        return json.dumps(body["response_format"]["json_schema"]["schema"])

    for dim in DIMENSIONS:
        assert schema(dim, conditional) == json.dumps(wire_schema(legacy[dim]["schema"]))
    assert schema("diligence", conditional) != schema("diligence", plain)


@pytest.mark.parametrize("must_not_share", [None, CONDITIONAL])
def test_item_21_changes_only_the_description_request(spec, older, must_not_share):
    """L523: Description adds the three prompt inserts and two wire schema values; the
    other dimensions keep their message and body bytes."""
    for task in (1, 2):
        values = effective(task, must_not_share)
        for dim in DIMENSIONS:
            new, old = (build_messages(rubric, dim, values, PACKET) for rubric in (spec, older))
            bodies = [
                build_request(rubric, dim, rows, facts=values, model="m", nonce="n")
                for rubric, rows in ((spec, new), (older, old))
            ]
            if dim != "description":
                assert new == old and json.dumps(bodies[0]) == json.dumps(bodies[1])
                continue
            assert before_item_21(new[0]["content"]) == old[0]["content"] != new[0]["content"]
            schemas = [body["response_format"]["json_schema"]["schema"] for body in bodies]
            assert json.dumps(schema_before_item_21(schemas[0])) == json.dumps(schemas[1])


def test_builders_read_no_files_after_rubric_loading(spec):
    inputs = (effective(1), effective(2, CONDITIONAL))

    def blocked(*args, **kwargs):
        raise AssertionError("file read after rubric loading")

    patches = [
        mock.patch("builtins.open", blocked),
        mock.patch.object(io, "open", blocked),
        mock.patch.object(os, "open", blocked),
        *(mock.patch.object(Path, name, blocked) for name in ("open", "read_bytes", "read_text")),
    ]
    for patch in patches:
        patch.start()
    try:
        for facts in inputs:
            for dim in DIMENSIONS:
                messages = build_messages(spec, dim, facts, PACKET)
                build_request(spec, dim, messages, facts=facts, model="m", nonce="n")
    finally:
        for patch in patches:
            patch.stop()


@pytest.mark.parametrize("dimension", ["delegaton", "Description", "", "all", SENTINEL])
def test_wrong_dimension_raises_a_fixed_code(spec, dimension):
    with pytest.raises(RubricError, match="^unknown_dimension$"):
        build_messages(spec, dimension, effective(1), PACKET)
    with pytest.raises(RubricError, match="^unknown_dimension$"):
        build_request(spec, dimension, [], facts=effective(1), model="m", nonce="n")


def printed(capsys):
    out, err = capsys.readouterr()
    assert SENTINEL not in out + err and "7f3a" not in out + err
    return json.loads(out)
