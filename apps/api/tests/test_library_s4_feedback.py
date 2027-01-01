"""Card, chat and tip readers use the same frozen selection, even with the same label."""

import json
from types import SimpleNamespace

import pytest
from aiw_scoring.engine_api import step_questions
from aiw_scoring.library import load_entries, load_snapshot

from app.services import steps_chat, steps_checkpoint_binding, steps_judging, steps_scoring
from app.services.steps_af_phrases import AF_PHRASES
from app.services.steps_feedback import af_steps, af_steps_line
from app.services.scoring_unit_validation import ScoringUnitError
from scripts.persona_run.player import tasks
from steps_chat_bundle import steps_chat_bundle
from steps_unit import envelope, reference, with_sha
from test_steps_wording import records
import test_build_library_unit as builder

source_bundle = builder.source_bundle


@pytest.mark.parametrize("snapshot", ["s4", "s3"])
def test_session_feedback_questions(snapshot, source_bundle, tmp_path, monkeypatch):
    output = tmp_path / snapshot
    assert builder.build.main([str(source_bundle), str(output), builder.LABEL, "--snapshot", snapshot]) == 0
    unit = with_sha(builder.unit_at(output))
    instrument = envelope({"scoring_binding": reference(unit)}, scoring_unit=unit)
    expected = step_questions()
    if snapshot == "s4":
        entries = load_entries(snapshot=load_snapshot(snapshot))
        for key in ("dis_4", "des_2"):
            assert entries[key]["question"] != expected[key]
            expected[key] = entries[key]["question"]

    assert [task.questions["dis_4"] for task in tasks(unit)] == [expected["dis_4"]] * 2

    trace = SimpleNamespace(task=1, sessions=[dict(id="s", instrument_snapshot=instrument)],
                            workspace_messages=[], events=[], artifact_revisions=[])
    for module in (steps_chat, steps_scoring):
        monkeypatch.setattr(module, "steps_packet_inputs", lambda **kw: (trace, None))
        monkeypatch.setattr(module, "cards_evidence", lambda *_: steps_chat_bundle())
    monkeypatch.setattr(steps_chat, "_final_files", lambda items, _: items)
    section = dict(key="discernment", score_out_of_5=3, did_well=[],
                   improve=[dict(line_id="dis_4"), dict(line_id="dis_2")])
    delegation = dict(key="delegation", score_out_of_5=3, did_well=[], improve=[dict(line_id="del_11")])
    description = dict(key="description", score_out_of_5=2, did_well=[],
                       improve=[dict(line_id=key) for key in ("des_2", "des_3", "des_16", "des_20")])
    served = ({}, {"debrief": {"fluency_sections": [section, description, delegation], "overall_score_out_of_5": 2}})
    score = SimpleNamespace(scorer_version="fixture", task_family_version="fixture")
    chat = steps_chat.steps_chat_record(score, tenant_id="tenant_a", session_id="s", served=served)
    for reader in ("chat", "tips"):
        data = steps_chat.feedback_reader_input(chat["feedback_bundle"], reader=reader)
        moves = {move["move_id"]: move for move in data["moves"]}
        assert moves["dis_4"]["rule"] == expected["dis_4"]
        assert moves["des_2"]["rule"] == expected["des_2"]
        basis = moves["del_11"]["credit_conditions"]
        assert basis["whole_draft_as_basis_counts"] is (snapshot == "s4")
        assert not basis["editing_existing_text_counts"]
        assert not moves["dis_2"]["credit_conditions"]["a_request_alone_counts"]
        assert chat["feedback_bundle"].get("description_any_time", False) == (snapshot == "s4")
        assert ("credit_conditions" in moves["des_16"]) == (snapshot == "s4")
        for key in ("des_3", "des_20"):
            conditions = moves[key]["credit_conditions"]
            if snapshot == "s3":
                assert conditions["before_first_ai_revision_of_target_file"]
            else:
                assert "before_first_ai_revision_of_target_file" not in json.dumps(data)

    monkeypatch.setattr(steps_checkpoint_binding, "clip_event_records", lambda *_: (trace, None))
    monkeypatch.setattr(steps_scoring, "steps_engine_sha", lambda: "fixture")
    monkeypatch.setattr(steps_scoring, "open_steps_transport", lambda **kw: SimpleNamespace(route="stub", sleep=None))
    monkeypatch.setattr(steps_scoring, "_record_calls", lambda *_: None)
    monkeypatch.setattr(steps_scoring, "write_cards", lambda *args, **kw: SimpleNamespace(questions=kw["step_questions"], failure_code=None))

    class Checked(Exception):
        pass

    def check_inputs(*, resolved, wording, context, job, **kwargs):
        scored = SimpleNamespace(facts=resolved.facts[1])
        assert steps_scoring._write_cards(scored, resolved, trace, instrument, context, job, wording).questions == expected
        prior, current = records(resolved.rubric, ["dis_4"])
        assert af_steps(prior, current, resolved.rubric, wording) == [{"step_id": "dis_4", "name": expected["dis_4"]}]
        prior, current = records(resolved.rubric, ["des_2"])
        steps = af_steps(prior, current, resolved.rubric, wording)
        assert steps == [{"step_id": "des_2", "name": expected["des_2"]}]
        phrase = entries["des_2"]["phrase"] if snapshot == "s4" else AF_PHRASES["des_2"]
        assert phrase in af_steps_line(steps, wording)
        raise Checked

    monkeypatch.setattr(steps_judging, "judge_steps", check_inputs)
    inputs = SimpleNamespace(session=SimpleNamespace(id="s", instrument_snapshot=instrument), event_boundaries={})
    with pytest.raises(Checked):
        steps_scoring.score_steps(SimpleNamespace(tenant_id="tenant_a", id="job", attempt_count=1, max_attempts=3), inputs, "run")


def admit(folder, unit):
    bundle = builder.scenario_bundles.read_folder(folder)
    builder.check_scoring_unit(
        builder.ScoringUnit.model_validate(unit),
        builder.TaskFamilyFlowConfig.model_validate(bundle["manifest"]["flow_config"]),
        {key: [builder.SourcePackMaterial.model_validate(row) for row in rows]
         for key, rows in bundle["materials"].items()},
    )


@pytest.mark.parametrize("snapshot", ["s3", "s4"])
def test_plain_candidates_admission(source_bundle, tmp_path, snapshot):
    folder = tmp_path / snapshot
    assert builder.build.main([str(source_bundle), str(folder), builder.LABEL, "--snapshot", snapshot]) == 0
    unit = builder.unit_at(folder)
    rubric = json.loads(unit["files"][unit["rubric"]])
    rubric.pop("library")
    rubric["exclude_items"] = ["dis_8", "dis_9", "dis_10"]
    unit["files"][unit["rubric"]] = json.dumps(rubric)
    builder.compiled(unit)
    if snapshot == "s4":
        with pytest.raises(ScoringUnitError, match="^scoring_draft16_library_required$"):
            admit(folder, unit)
    else:
        admit(folder, unit)


@pytest.mark.parametrize("snapshot,field", [("s3", "library"), ("s4", "library"), ("s4", "candidates_contract")])
def test_mismatched_library_contract(source_bundle, tmp_path, snapshot, field):
    units = {}
    for name in ("s3", "s4"):
        folder = tmp_path / name
        assert builder.build.main([str(source_bundle), str(folder), builder.LABEL, "--snapshot", name]) == 0
        units[name] = builder.unit_at(folder)
    unit = units.pop(snapshot)
    other = next(iter(units.values()))
    rubric = json.loads(unit["files"][unit["rubric"]])
    rubric[field] = json.loads(other["files"][other["rubric"]])[field]
    unit["files"][unit["rubric"]] = json.dumps(rubric)
    with pytest.raises(ScoringUnitError, match="^scoring_library_plan_mismatch$"):
        admit(tmp_path / snapshot, unit)


@pytest.mark.parametrize("subset", [False, True])
def test_upgrade_matches_direct_s4(source_bundle, tmp_path, subset):
    if subset:
        from test_scoring_unit_dimensions import one_task_bundle

        source_bundle = one_task_bundle(source_bundle, tmp_path / "one", ["discernment"])
    s3, direct, upgraded = (tmp_path / name for name in ("s3", "direct", "upgraded"))
    assert builder.build.main([str(source_bundle), str(s3), builder.LABEL]) == 0
    for source, output in ((source_bundle, direct), (s3, upgraded)):
        assert builder.build.main([str(source), str(output), "acme_hr_v9", "--snapshot", "s4"]) == 0
    path = builder.unit_at(direct)["rubric"]
    assert (direct / "scoring" / path).read_bytes() == (upgraded / "scoring" / path).read_bytes()
    with pytest.raises(builder.build.BuildRefusal, match="build_library_source_already_library"):
        builder.build.convert(upgraded / "scoring", "acme_hr_v10", "s4")


@pytest.mark.parametrize("description_only", [False, True])
def test_s4_upgrade_selection(source_bundle, tmp_path, description_only):
    from test_scoring_unit_dimensions import one_task_bundle

    if description_only:
        source_bundle = one_task_bundle(source_bundle, tmp_path / "one", ["description"])
    s3, s4 = tmp_path / "s3", tmp_path / "s4"
    assert builder.build.main([str(source_bundle), str(s3), builder.LABEL]) == 0
    options = [] if description_only else ["--omit-dil-4"]
    assert builder.build.main([str(s3), str(s4), "acme_hr_v9", "--snapshot", "s4", *options]) == 0
    unit = builder.unit_at(s4)
    admit(s4, unit)
    choice = json.loads(unit["files"][unit["rubric"]])["library"]
    assert choice["snapshot"]["file"].endswith("/s4.json")
    if description_only:
        assert unit["dimensions"] == ["description"]
        assert all(key.startswith("des_") for key in choice["items"])
    else:
        assert "dil_4" not in choice["items"]
        assert {"dil_5", "dil_10"} <= choice["items"].keys()


def test_s4_restores_gates_for_s3_source_without_removals(source_bundle, tmp_path):
    s3, s4 = tmp_path / "s3", tmp_path / "s4"
    assert builder.build.main([str(source_bundle), str(s3), builder.LABEL]) == 0
    path = s3 / "scoring" / builder.unit_at(s3)["rubric"]
    data = json.loads(path.read_bytes())
    for key in ("dil_4", "dil_5", "dil_10"):
        del data["library"]["items"][key]
    path.write_text(json.dumps(data))
    assert builder.build.main([str(s3), str(s4), "acme_hr_v9", "--snapshot", "s4"]) == 0
    unit = builder.unit_at(s4)
    items = json.loads(unit["files"][unit["rubric"]])["library"]["items"]
    assert "dil_4" not in items
    assert {"dil_5", "dil_10"} <= items.keys()
    with pytest.raises(builder.build.BuildRefusal, match="build_library_omit_dil_4_requires_s4_diligence"):
        builder.build.convert(source_bundle / "scoring", builder.LABEL, omit_dil_4=True)


@pytest.mark.parametrize("any_time", [False, True])
def test_description_prompts(any_time):
    from app.services import feedback_prompts, steps_chat_prompt

    bundle = steps_chat_bundle()
    if any_time:
        bundle["description_any_time"] = True
    chat = steps_chat_prompt.chat_system_message(bundle)
    repair = feedback_prompts.steps_tip_repair_prompt(bundle)
    assert ("put your own example in your first message" in chat) != any_time
    assert ("A direction to the AI can come at any point" in chat) == any_time
    assert ("Tell the AI one rule that the plan must follow" in chat) == any_time
    check = feedback_prompts.steps_tip_check_prompt([SimpleNamespace(move_id="des_3")], any_time=any_time)
    assert (feedback_prompts.CHECK_TIMING in check) != any_time
    assert (feedback_prompts.REPAIR_TIMING in repair) != any_time
    assert "For des_3 only" in check
    for prompt in (chat, repair):
        assert ("Name a message by its place or its topic" in prompt) == any_time
        assert ('Say "your first message"' in prompt) != any_time
        assert "before_first_ai_revision_of_target_file" not in prompt


def test_s4_card_and_checkpoint(source_bundle, tmp_path, monkeypatch):
    from aiw_scoring.engine_api import card_assets_digest, checkpoint_digest
    from app.services.feedback_prose import writing_standard
    from app.services.steps_smoke_transport import SmokeStepsTransport
    from test_aiw_scoring_package import records as synthetic_records
    from test_feedback_assistant import CONTEXT
    from test_steps_smoke_units import _card_evidence

    folder = tmp_path / "s4"
    assert builder.build.main([str(source_bundle), str(folder), builder.LABEL, "--snapshot", "s4"]) == 0
    resolved = builder.compiled(builder.unit_at(folder))
    session = synthetic_records()
    session.sessions[0]["policy"]["cowork_brief"]["deliverables"][0]["key"] = "rider_notice"
    session.events[-1]["payload"]["workspace_deliverables"][0]["deliverable_key"] = "rider_notice"
    evidence = _card_evidence(session, SimpleNamespace(facts=resolved.facts[1]))
    monkeypatch.setattr(steps_scoring, "cards_evidence", lambda *_: evidence)
    monkeypatch.setattr(steps_scoring, "_record_calls", lambda *_: None)
    monkeypatch.setattr(steps_scoring, "open_steps_transport", lambda context: SmokeStepsTransport("steps_judge"))
    manifest = {}

    def load(job, run_id, binding, protected, restore):
        manifest.update(binding)
        return {}

    monkeypatch.setattr(steps_judging.checkpoints, "load", load)
    monkeypatch.setattr(steps_judging.checkpoints, "save", lambda *_: None)
    inputs = SimpleNamespace(session=SimpleNamespace(policy={}, instrument_snapshot={}), events=[], event_boundaries={})
    job = SimpleNamespace(tenant_id=CONTEXT.tenant_id, id="job", target_id=session.session_id, attempt_count=1, max_attempts=3)
    wording = steps_chat.steps_wording(None, library_questions=resolved.library_questions,
                                      library_phrases=resolved.library_phrases)
    scored, _ = steps_judging.judge_steps(
        job=job, inputs=inputs, run_id="run", resolved=resolved, records=session, task1=None,
        prior=None, pins={}, engine_sha="fixture", wording=wording, context=CONTEXT, order=("description",),
    )
    assert manifest["card_assets_sha256"] == card_assets_digest(any_time=True)
    assert manifest["writing_sha256"] == checkpoint_digest(writing_standard(True))
    transport = SmokeStepsTransport("steps_cards")
    send = transport.send
    systems = []

    def capture(body):
        systems.append(json.loads(body)["messages"][0]["content"])
        return send(body)

    monkeypatch.setattr(transport, "send", capture)
    monkeypatch.setattr(steps_scoring, "open_steps_transport", lambda context: transport)
    assert steps_scoring._write_cards(scored, resolved, session, {}, CONTEXT, job, wording)
    assert systems and all("Name a message by its place or its topic" in system for system in systems)
