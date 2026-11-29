"""D3 package-byte contracts and synthetic comparison evidence."""

import base64
import difflib
import hashlib
import json
import stat
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from l630_fixture import acme_v8_unit
from library_fixture import acme_unit
from local_run_fixture import make_world
from test_d2_local import d2, dr
from test_engine_packet import A1
from test_engine_score import answers

from aiw_scoring.engine_api import Response
from aiw_scoring.library import canonical, library_root, load_snapshot
from aiw_scoring.library_selection import library_choice, library_choice_for


class DelegationFake:
    def __init__(self, inject: bool = False) -> None:
        self.bodies: list[dict] = []
        self.inject = inject

    def send(self, body: bytes) -> Response:
        request = json.loads(body)
        assert request["response_format"]["json_schema"]["name"] == "delegation_steps"
        assert request["model"] == d2.MODEL and request["reasoning_effort"] == "high"
        self.bodies.append(request)
        properties = request["response_format"]["json_schema"]["schema"]["properties"]
        value = {key: row for key, row in answers()["delegation"].items() if key in properties}
        value["del_choices"] = []
        reasoning = ""
        if self.inject and "del_reassigns" not in properties:
            self.inject = False
            value["del_reassigns"] = []
            value["cannot_assess_items"] = [{"item": "del_5", "reason": "absent_record"}]
            reasoning = "item 5; 5"
        envelope = {"choices": [{"message": {
            "content": json.dumps(value), "reasoning_content": reasoning,
        }}]}
        return Response(200, json.dumps(envelope).encode(), {"x-litellm-attempted-retries": "2"})


@pytest.fixture
def delegation_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # The exclusion reader is independently exercised against synthetic label files.
    import d2_arms

    _, snapshot = make_world(tmp_path, monkeypatch)
    monkeypatch.setattr(d2_arms, "locked_ids", lambda folder: {
        f"synthetic-locked-{person}-{task}" for person in range(40) for task in (1, 2)
    })
    monkeypatch.setattr(d2_arms, "locked_people", lambda snapshot, locked: 40)
    out = tmp_path / "delegation"
    counts = d2.plan(snapshot, out, people=1, comparison="delegation",
                     exclude_locked=tmp_path / "synthetic-labels")
    assert counts["initial_delegation_calls"] == 6
    assert counts["final_locked_overlap"] == 0
    return out


def delegation_requests(unit: Any, task: int) -> tuple[bytes, dict]:
    facts = d2.check_facts(unit.rubric, task, unit.facts[task], d2.facts_overlay(unit.binding))
    package = d2.generate_prompts(unit.rubric, facts)
    body = d2.bodies(unit.rubric, dict(facts=facts, packet=""))["delegation"]
    return package.instructions["delegation"], body["response_format"]["json_schema"]["schema"]


@pytest.mark.parametrize("task", [1, 2])
def test_delegation_arms_match_package_cuts(task: int) -> None:
    units = d2.units("delegation")
    full, before, cut = [d2.compile_unit(**units[key]) for key in ("full", *d2.ARMS)]
    before_text, before_schema = delegation_requests(before, task)
    assert (before_text, before_schema) == delegation_requests(full, task)
    assert hashlib.sha256(before_text).hexdigest().startswith("65e9db87")
    assert hashlib.sha256(canonical(before_schema)).hexdigest().startswith("79aaca4d")
    cut_text, cut_schema = delegation_requests(cut, task)
    v7_text, _ = delegation_requests(acme_unit(), task)
    v8_text, v8_schema = delegation_requests(acme_v8_unit("s2"), task)
    assert cut_schema == v8_schema
    assert hashlib.sha256(cut_text).hexdigest().startswith("154faa52")
    assert hashlib.sha256(canonical(cut_schema)).hexdigest().startswith("06cf46d6")
    lines = [text.splitlines(keepends=True) for text in (before_text, cut_text, v7_text, v8_text)]
    changes = [op for op in difflib.SequenceMatcher(None, lines[1], lines[3]).get_opcodes()
               if op[0] != "equal"]
    assert changes == [("replace", 6, 7, 6, 7)]
    recovery_ops = difflib.SequenceMatcher(None, lines[0], lines[1]).get_opcodes()
    acme_ops = difflib.SequenceMatcher(None, lines[2], lines[3]).get_opcodes()
    assert recovery_ops == acme_ops
    for tag, start, end, other_start, other_end in recovery_ops:
        if tag != "equal":
            assert lines[0][start:end] == lines[2][start:end]
            assert lines[1][other_start:other_end] == lines[3][other_start:other_end]
    choice = library_choice(cut.rubric)
    assert Path(choice["snapshot"]["file"]).name == "s2.json"
    assert choice["snapshot"]["sha256"] == hashlib.sha256(
        (library_root() / "snapshots/s2.json").read_bytes()
    ).hexdigest()
    assert choice["snapshot"]["sha256"].startswith("dc8e5ca4")
    assert set(choice["items"]) == set(library_choice_for(full)["items"]) - {"del_5"}
    assert all(value == load_snapshot("s2")["items"][key]
               for key, value in choice["items"].items())


def test_s1_repin_is_refused_before_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import d2_arms

    _, snapshot = make_world(tmp_path, monkeypatch)
    monkeypatch.setattr(d2_arms, "repin_engine", lambda rubric: None)
    with pytest.raises(ValueError, match="library_snapshot_not_s2"):
        d2.plan(snapshot, tmp_path / "refused", people=1, comparison="delegation",
                exclude_locked=tmp_path / "synthetic-labels")
    assert not (tmp_path / "refused/manifest.json").exists()


@pytest.mark.parametrize("dimension", ["description", "discernment", "diligence"])
def test_other_dimension_diff_refused_before_send(
    delegation_plan: Path, monkeypatch: pytest.MonkeyPatch, dimension: str, tmp_path: Path
) -> None:
    manifest = d2.load_manifest(delegation_plan)
    for row in manifest["sessions"].values():
        for dim in ("description", "discernment", "diligence"):
            assert row["hashes"]["score-cut"][dim] == row["hashes"]["library-cut"][dim]
    original = d2.build_request

    def changed(rubric: Any, dim: str, messages: list[dict], **kwargs: Any) -> dict:
        body = original(rubric, dim, messages, **kwargs)
        if dim == dimension and library_choice(rubric):
            body["response_format"]["json_schema"]["strict"] = False
        return body

    monkeypatch.setattr(d2, "build_request", changed)
    fake = DelegationFake()
    with pytest.raises(ValueError, match="request_hash_mismatch"):
        d2.run(delegation_plan, transport=fake)
    assert not fake.bodies
    _, snapshot = make_world(tmp_path / "other", monkeypatch)
    out = tmp_path / "refused"
    counts = d2.plan(snapshot, out, people=1, comparison="delegation",
                     exclude_locked=tmp_path / "synthetic-labels")
    assert counts["accepted_sessions"] == 0
    assert set(d2.load_manifest(out)["refused"].values()) == {
        f"non_delegation_request_differs:{dimension}"
    }
    assert d2.run(out, transport=fake)["finished"] == 0
    assert not fake.bodies


def test_delegation_fixture_tables_full_cells_and_scans(delegation_plan: Path) -> None:
    fake = DelegationFake(inject=True)
    assert d2.run(delegation_plan, transport=fake, max_workers=1)["done"] == 6
    assert len(fake.bodies) == 7
    assert d2.run(delegation_plan, transport=fake, max_workers=1)["cached"] == 6
    assert len(fake.bodies) == 7
    manifest = d2.load_manifest(delegation_plan)
    assert manifest["comparison"] == "delegation"
    assert set(manifest["items"]) == {"del_6", "del_9", "del_10", "del_11"}
    assert manifest["gates"] == ["del_12"]
    assert set(manifest["removed_fields"]) == {"del_reassigns"}
    for sid in manifest["sessions"]:
        for name in d2.PASSES:
            value = d2.read_json(delegation_plan / "results" / sid / f"{name}.json")
            assert "del_5" not in value["cell"]["item_statuses"]
            if name in ("A", "B"):
                assert "del_5" in value["cell_full"]["item_statuses"]
            else:
                assert "cell_full" not in value
    result = dr.report(delegation_plan)
    for row in result["comparisons"]:
        assert row["compared"] == row["agree"] == 2
        assert row["missing"] == row["moved"] == 0
    full_rows = [row for row in result["comparisons"] if row["kind"] == "level_v7_rule"]
    assert {row["pair"] for row in full_rows} == {"A:library-cut", "B:library-cut"}
    del5 = [row for row in result["comparisons"] if row["item"] == "del_5"]
    assert len(del5) == 1 and del5[0]["pair"] == "A:B"
    flagged = [row for row in result["scan"]
               if row["content_removed_fields"] and row["pass"] == "library-cut"]
    assert len(flagged) == 1
    assert flagged[0]["content_removed_cannot_assess"] == 1
    assert flagged[0]["reasoning_explicit_references"] == 1
    assert flagged[0]["reasoning_ambiguous_numbers"] == 1
    assert result["summary"]["proxy_retries_total"] == 14
    assert result["summary"]["del_5"]["A"]["applies"] == 2
    assert result["summary"]["del_5"]["A"]["no"] == 2
    assert result["summary"]["del_5"]["B"]["yes"] == 0
    assert (delegation_plan / "delegation-lists.csv").is_file()
    assert all(row["moved"] == 0 for row in result["delegation_lists"])
    assert {row["item"] for row in result["delegation_lists"]} == {
        "del_choices", "del_acts_on_findings", "del_directs_on_draft", "del_no_basis_handoffs",
    }
    assert all(row["compared"] + row["missing"] == 2 for row in result["delegation_lists"])
    assert result["summary"]["primary_measure"]["margin_sessions"] == 4
    assert result["summary"]["primary_measure"]["decision"] == "v8_unchanged"
    for path in delegation_plan.rglob("*"):
        assert stat.S_IMODE(path.stat().st_mode) == (0o700 if path.is_dir() else 0o600)


@pytest.mark.parametrize(
    "a_lengths,b_lengths,cut_lengths,direction,noise_counts,cut_counts,decision", [
        ((3, 2, 2), (2, 2, 2), (2, 2, 2), "down", (1, 1, 0), (1, 0), "v8_unchanged"),
        ((3, 2, 2), (2, 2, 2), (2, 1, 1), "down", (1, 1, 0), (3, 2), "prompt_work"),
        ((3, 2, 2), (2, 2, 2), (2, 1, 2), "down", (1, 1, 0), (2, 1), "v8_unchanged"),
        ((1, 1, 1), (2, 1, 1), (2, 2, 2), "up", (1, 0, 1), (3, 2), "prompt_work"),
        ((3, 2, 2), (2, 3, 2), (1, 1, 2), "down", (2, 1, 1), (2, 2), "v8_unchanged"),
    ], ids=("one_shorter", "both_down", "one_pair_only", "both_up", "mixed_ab_directions"),
)
def test_list_lengths_split_on_del5_and_count_act_losses(
    delegation_plan: Path, a_lengths: tuple, b_lengths: tuple, cut_lengths: tuple,
    direction: str, noise_counts: tuple, cut_counts: tuple, decision: str,
) -> None:
    d2.run(delegation_plan, transport=DelegationFake(), max_workers=1)
    manifest = d2.load_manifest(delegation_plan)
    template = manifest["sessions"][A1]
    original = {name: d2.read_json(delegation_plan / "results" / A1 / f"{name}.json")
                for name in d2.PASSES}
    manifest["sessions"] = {f"synthetic-list-{index}": template for index in range(3)}
    d2.write_json(delegation_plan / "manifest.json", manifest)
    lengths = dict(A=a_lengths, B=b_lengths, **{"library-cut": cut_lengths})
    down_rule = (
        "For one Delegation list field, in the del_5 group, A:library-cut and B:library-cut "
        "each have more sessions with a shorter list (down) than A:B has sessions with a "
        "changed list (moved, either direction)."
    )
    for active in (True, False):
        for index, sid in enumerate(manifest["sessions"]):
            for name in d2.PASSES:
                value = deepcopy(original[name])
                if name in ("A", "B"):
                    value["cell_full"]["item_statuses"]["del_5"] = (
                        "yes" if active else "not_applicable"
                    )
                value["cell"]["raw_answer"]["del_directs_on_draft"] = [
                    f"M{number + 1}" for number in range(lengths[name][index])
                ]
                d2.write_json(delegation_plan / "results" / sid / f"{name}.json", value)
        result = dr.report(delegation_plan)
        rows = {row["pair"]: row for row in result["delegation_lists"]
                if row["item"] == "del_directs_on_draft" and row["del_5_applies"] == int(active)}
        assert tuple(rows["A:B"][key] for key in ("moved", "down", "up")) == noise_counts
        assert tuple(rows[f"{name}:library-cut"][direction] for name in ("A", "B")) == cut_counts
        assert result["summary"]["primary_measure"]["decision"] == (
            decision if active else "v8_unchanged"
        )
        assert result["summary"]["del_5"]["A"]["yes"] == (3 if active else 0)
        assert down_rule in result["summary"]["decision_rule"]
        assert down_rule.replace("shorter list (down)", "longer list (up)") in (
            result["summary"]["decision_rule"]
        )


def test_delegation_reply_scan_distinguishes_explicit_and_bare_numbers() -> None:
    content = dict(del_ai_step_fails=[], del_reassigns=[],
                   cannot_assess_items=[dict(item="del_5")])
    message = dict(content=json.dumps(content), reasoning_content=(
        "del_5; item 5; items 5; Delegation item 5; 5; 15; 50"
    ))
    row = dict(session_id="synthetic-scan", pass_="A", attempt=1,
               reply=dict(body=base64.b64encode(json.dumps({
                   "choices": [dict(message=message)],
               }).encode()).decode()))
    row["pass"] = row.pop("pass_")
    scan = dr.scan_reply(row, {"del_ai_step_fails", "del_reassigns"}, "delegation")
    assert scan["content_removed_fields"] == 2
    assert scan["content_removed_cannot_assess"] == 1
    assert scan["reasoning_explicit_references"] == 4
    assert scan["reasoning_ambiguous_numbers"] == 1


def test_missing_full_cell_is_counted_and_level_margin_is_strict(delegation_plan: Path) -> None:
    d2.run(delegation_plan, transport=DelegationFake(), max_workers=1)
    path = delegation_plan / "results" / A1 / "A.json"
    value = d2.read_json(path)
    del value["cell_full"]
    value["cell"]["level"] = 5
    d2.write_json(path, value)
    result = dr.report(delegation_plan)
    full = [row for row in result["comparisons"] if row["kind"] == "level_v7_rule"
            and row["pair"] == "A:library-cut"]
    assert full[0]["compared"] == full[0]["missing"] == 1
    assert all(row["compared"] + row["missing"] == 2 for row in result["comparisons"])
    assert result["summary"]["primary_measure"]["decision"] == "incomplete"


def test_primary_measure_triggers_only_beyond_four_sessions(delegation_plan: Path) -> None:
    d2.run(delegation_plan, transport=DelegationFake(), max_workers=1)
    manifest = d2.load_manifest(delegation_plan)
    template = manifest["sessions"][A1]
    original = {name: d2.read_json(delegation_plan / "results" / A1 / f"{name}.json")
                for name in d2.PASSES}
    for count in (4, 5):
        manifest["sessions"] = {}
        for index in range(80):
            sid = f"synthetic-margin-{index}"
            manifest["sessions"][sid] = template
            for name in d2.PASSES:
                value = deepcopy(original[name])
                value["cell"]["level"] = int(name == "library-cut" and index < count) + 1
                d2.write_json(delegation_plan / "results" / sid / f"{name}.json", value)
        d2.write_json(delegation_plan / "manifest.json", manifest)
        primary = dr.report(delegation_plan)["summary"]["primary_measure"]
        assert primary["decision"] == ("v8_unchanged" if count == 4 else "prompt_work")


def test_structured_choices_have_separate_list_and_set_changes(delegation_plan: Path) -> None:
    d2.run(delegation_plan, transport=DelegationFake(), max_workers=1)
    choices = [dict(id=f"synthetic-choice-{number}", decided_by=["M1"], handed_with_basis=[])
               for number in range(2)]
    for name, answer in (("A", choices), ("B", list(reversed(choices)))):
        path = delegation_plan / "results" / A1 / f"{name}.json"
        value = d2.read_json(path)
        value["cell"]["raw_answer"]["del_choices"] = answer
        d2.write_json(path, value)
    rows = {(row["pair"], row["kind"], row["item"]): row
            for row in dr.report(delegation_plan)["comparisons"]}
    assert rows["A:B", "item_answer", "del_6"]["moved"] == 1
    assert rows["A:B", "item_answer_set", "del_6"]["moved"] == 0
