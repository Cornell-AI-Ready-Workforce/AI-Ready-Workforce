"""The engine runs from a copy of the package outside the repository, by resource path."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import MappingProxyType

import pytest
from test_engine_packet import A1, A2, write_snapshot
from test_engine_request import facts_for
from test_engine_score import COHORT, DIMS, answers, rubric_tree, snapshot_rows

from aiw_scoring.rubric import (
    SCHEMAS,
    PackageRoot,
    RubricError,
    _safe_path,
    load_package_rubric,
    load_rubric,
)

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "aiw_scoring"
MARKER = Path("schemas") / "steps_v6" / "snap-d11-r1.sha256"
SHEETS = [Path("rating") / f"facts-sheet-v1-task{task}.json" for task in (1, 2)]

# Runs in a fresh interpreter. The package under argv[1] comes first on sys.path and
# the repository src folder is removed. The audit hook lists every file opened in the
# repository (argv[2]) outside the venv. Modules named in argv[6] cannot be imported.
SCRIPT = r"""
import json, os, sys
from pathlib import Path

site, repo, venv = (Path(arg).resolve() for arg in sys.argv[1:4])
mode, inputs, blocked = sys.argv[4], json.loads(sys.argv[5]), set(sys.argv[6].split(","))
blocked.discard("")
kept = [p for p in sys.path if p and Path(p).resolve() != repo / "src"]
extra = [p for p in sys.argv[7].split(os.pathsep) if p]
sys.path[:] = [str(site), *extra, *kept]
opened = []


def audit(event, args):
    if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
        path = Path(os.fsdecode(args[0])).resolve()
        if path.is_relative_to(repo) and not path.is_relative_to(venv):
            opened.append(str(path))


sys.addaudithook(audit)


class Block:
    def find_spec(self, name, path=None, target=None):
        if name.rpartition(".")[2] in blocked:
            raise ModuleNotFoundError(f"blocked: {name}")


sys.meta_path.insert(0, Block())


def plain(value):
    if hasattr(value, "items"):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    return value


import aiw_scoring.engine_api as api

result = dict(package=str(Path(api.__file__).resolve().parent))
if mode == "rubric":
    pins = {name: Path(path).read_bytes() for name, path in inputs["pins"].items()}
    binding = api.load_package_binding(inputs["binding"], outside_pins=pins)
    spec = api.load_package_rubric(inputs["name"], outside_pins={}, binding=binding)
    overlay = api.facts_overlay(binding)
    for task in (1, 2):
        facts = json.loads(pins[f"rating/facts-sheet-v1-task{task}.json"])
        api.check_facts(spec, task, facts, overlay)
    result.update(
        sha256=spec.sha256,
        base=spec.base.sha256,
        receipts=plain(spec.receipts),
        overlay=overlay,
        tier_source=plain(spec.binding.specification["tier_source"]),
    )
else:
    from aiw_scoring.archive import packet_inputs_from_snapshot
    from aiw_scoring.rubric import load_rubric
    from aiw_scoring.scenario_binding import load_binding

    class Stub:
        def send(self, body):
            schema = json.loads(body)["response_format"]["json_schema"]["name"]
            content = inputs["contents"][schema.removesuffix("_steps")]
            reply = {"choices": [{"message": {"content": content}}]}
            return api.Response(200, json.dumps(reply).encode())

    binding = load_binding(inputs["binding"], root=inputs["root"])
    spec = load_rubric(inputs["rubric"], root=inputs["root"], binding=binding)
    packets = packet_inputs_from_snapshot(inputs["snapshot"], inputs["sessions"], inputs["cohort"])
    for sid in inputs["sessions"]:
        records, task1 = packets[sid]
        score = api.score_session(
            records,
            facts=inputs["facts"][str(records.task)],
            rubric=spec,
            scenario_id=inputs["scenario_id"],
            transport=Stub(),
            model="synthetic-model",
            reasoning_effort="high",
            dimension_order=inputs["order"],
            task1=task1,
            sleep=lambda _delay: None,
            jitter="low",
            budget=None,
            control=None,
        )
        runs = {dim: [run.answer, run.stage, run.failure] for dim, run in score.runs.items()}
        result[sid] = plain(
            dict(
                packet=score.packet.text,
                context=score.context,
                runs=runs,
                cells=score.cells,
                levels=score.levels,
                tier_source=score.tier_source,
            )
        )


def importable(name):
    try:
        __import__(name)
    except ModuleNotFoundError:
        return False
    return True


result.update(
    opened=opened,
    loaded=sorted(name for name in sys.modules if name.rpartition(".")[2] in blocked),
    importable=sorted(name for name in blocked if importable(name)),
)
print(json.dumps(result))
"""


def package_copy(destination, *, marker=True):
    """A copy of the package source; the d11 marker can be left out."""
    target = destination / "aiw_scoring"
    shutil.copytree(PACKAGE, target, ignore=shutil.ignore_patterns("__pycache__"))
    if not marker:
        (target / MARKER).unlink()
    return destination


def run_package(site, mode, inputs, *, blocked=(), path=(), cwd, check=True):
    """Run SCRIPT on the package below ``site``; ``path`` adds sys.path entries after it."""
    argv = [sys.executable, "-I", "-c", SCRIPT, str(site), str(ROOT), sys.prefix, mode]
    argv += [json.dumps(inputs), ",".join(blocked), os.pathsep.join(map(str, path))]
    done = subprocess.run(argv, capture_output=True, text=True, cwd=cwd, check=False)
    if not check:
        return done
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


def score_inputs(root):
    """The test_engine_score synthetic world, written as files outside the repository."""
    path, _, _ = rubric_tree(root / "rubric")
    snapshot = write_snapshot(root / "aiw-run-synthetic", snapshot_rows())
    return dict(
        rubric=str(path),
        binding=str(root / "rubric" / "binding.json"),
        root=str(root / "rubric"),
        snapshot=str(snapshot),
        sessions=[A1, A2],
        cohort=COHORT,
        facts={str(task): facts_for(task) for task in (1, 2)},
        contents={dim: json.dumps(value) for dim, value in answers().items()},
        order=DIMS,
        scenario_id="study1",
    )


def test_draft13_loads_from_a_package_copy_by_resource_path(tmp_path):
    site = package_copy(tmp_path / "site")
    pins = {}
    for sheet in SHEETS:
        pins[sheet.as_posix()] = str(tmp_path / sheet.name)
        shutil.copyfile(PACKAGE / sheet, tmp_path / sheet.name)
    binding = "src/aiw_research/schemas/rubrics/study1-binding.json"
    inputs = dict(name="study1-draft13.json", pins=pins, binding=binding)
    result = run_package(site, "rubric", inputs, cwd=tmp_path)
    assert result["package"] == str((site / "aiw_scoring").resolve())
    assert result["opened"] == []
    # The bound package rubric has the unbound repository rubric's hashes and receipts.
    expected = load_rubric(SCHEMAS / "study1-draft13.json")
    assert (result["sha256"], result["base"]) == (expected.sha256, expected.base.sha256)
    assert result["receipts"] == json.loads(json.dumps(dict(expected.receipts)))
    overlay = PACKAGE / "schemas" / "steps_v6" / "study1-facts-fields.json"
    assert result["overlay"] == json.loads(overlay.read_bytes())
    tiers = expected.specification["derivation"]["tiers"]["sha256"]
    assert result["tier_source"] == dict(scenario_id="study1", revision="draft_13", sha256=tiers)


@pytest.mark.parametrize(
    "change, code",
    [
        ("missing", "outside_pin_missing: rating/facts-sheet-v1-task2.json"),
        ("extra", "outside_pin_extra: rating/facts-sheet-v1-task3.json"),
        ("changed", "reference_hash_mismatch: rating/facts-sheet-v1-task1.json"),
        ("text", "outside_pin_not_bytes: rating/facts-sheet-v1-task1.json"),
        ("parent", "unsafe_reference: src/aiw_research/schemas/rubrics/../study1-draft13.json"),
    ],
)
def test_draft13_refuses_a_wrong_outside_pin_mapping(change, code):
    pins = {sheet.as_posix(): (PACKAGE / sheet).read_bytes() for sheet in SHEETS}
    task1, task2 = (sheet.as_posix() for sheet in SHEETS)
    name = "study1-draft13.json"
    if change == "missing":
        del pins[task2]
    elif change == "extra":
        pins["rating/facts-sheet-v1-task3.json"] = pins[task1]
    elif change == "changed":
        pins[task1] += b"\n"
    elif change == "text":
        pins[task1] = pins[task1].decode()
    else:
        name = "../study1-draft13.json"
    with pytest.raises(RubricError, match=f"^{re.escape(code)}$"):
        load_package_rubric(name, outside_pins=pins)


def test_a_package_load_reads_only_package_files_from_disk():
    root = PackageRoot(MappingProxyType({}), set())
    with pytest.raises(RubricError, match="^package_reference_required: rating/x.json$"):
        _safe_path(root, "rating/x.json")


def test_score_session_from_a_package_copy_equals_the_repository_package(tmp_path):
    inputs = score_inputs(tmp_path / "world")
    copy = run_package(package_copy(tmp_path / "site"), "score", inputs, cwd=tmp_path)
    repo = run_package(ROOT / "src", "score", inputs, cwd=tmp_path)
    assert copy["opened"] == [] and repo["opened"]
    assert copy["package"] != repo["package"] == str(PACKAGE)
    for sid in (A1, A2):
        assert copy[sid] == repo[sid]
        assert {run[2] for run in copy[sid]["runs"].values()} == {None}
