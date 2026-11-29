"""Frozen package and generic library assembly contracts; no research inputs."""

import json
import re
import shutil

import pytest
from draft7_fixture import DIMS, FACTS

from aiw_scoring.hashes import digest
from aiw_scoring.step_library_v6 import load_prompts
from aiw_scoring.step_prompts_v6 import BASELINE

ACTIVE = dict(FACTS, must_not_share=[dict(id="N1", text="Synthetic secret", markers=["SECRET"])])


def test_c2_inactive_assembly_preserves_every_base_byte():
    template, prompts, hashes = load_prompts(BASELINE, facts=FACTS)
    assert template.encode() == (BASELINE / "template.txt").read_bytes()
    for dim in DIMS:
        assert prompts[dim]["instructions"].encode() == (BASELINE / f"{dim}.txt").read_bytes()
        assert "dil_unshared_removals" not in prompts["diligence"]["schema"]["properties"]
    assert hashes == {name: digest((BASELINE / name).read_bytes()) for name in hashes}


def test_c2_active_library_places_every_block_in_each_declared_file():
    _, prompts, _ = load_prompts(BASELINE, facts=ACTIVE)
    library = BASELINE / "library"
    blocks = dict(
        re.findall(
            r"^=== (P\d+) [^\n]+ ===\n(.*?)^=== end ===$",
            (library / "dil_4.txt").read_text(),
            re.M | re.S,
        )
    )
    rows = [
        line.split(" | ")
        for line in (library / "dil_4.spec.txt").read_text().splitlines()
        if re.match(r"P\d+ ", line)
    ]
    assert rows and blocks
    neighbours = {"P1": "insert before", "P10": "insert after", "P9": "replace"}
    checked = set()
    for label, names, operation, encoded_anchor in rows:
        block_id = label.split()[0]
        block = blocks[block_id]
        for name in names.split(", "):
            assembled = prompts[name.removesuffix(".txt")]["instructions"]
            assert assembled.count(block) == 1, (block_id, name)
            if block_id not in neighbours:
                continue
            assert operation == neighbours[block_id]
            anchor = json.loads(encoded_anchor.removeprefix("starts "))
            base = (BASELINE / name).read_text().splitlines(keepends=True)
            positions = [
                i
                for i, line in enumerate(base)
                if (
                    line.startswith(anchor)
                    if encoded_anchor.startswith("starts ")
                    else line.rstrip("\n") == anchor
                )
            ]
            assert len(positions) == 1
            i = positions[0]
            if operation == "insert before":
                expected = block + base[i]
            elif operation == "insert after":
                expected = base[i] + block
            else:
                expected = base[i - 1] + block + base[i + 1]
                assert base[i] not in assembled
            assert expected in assembled, (block_id, name, operation)
            checked.add(operation)
    assert checked == {"insert before", "insert after", "replace"}


@pytest.mark.parametrize("duplicates", [0, 2])
def test_c2_missing_or_duplicate_anchor_stops_build(tmp_path, duplicates):
    shutil.copytree(BASELINE, tmp_path / "package")
    path = tmp_path / "package/diligence.txt"
    spec = (path.parent / "library/dil_4.spec.txt").read_text()
    anchor = json.loads(re.search(r'P9 .*? \| diligence.txt \| .*? \| (".*")', spec)[1])
    path.write_text(path.read_text().replace(anchor, "\n".join([anchor] * duplicates)))
    with pytest.raises(ValueError, match=rf"library_anchor.*dil_4.*P9.*{duplicates}"):
        load_prompts(path.parent, facts=ACTIVE)


def test_c2_library_discovery_uses_id_pair_and_declared_trigger(tmp_path):
    from aiw_scoring.step_library_v6 import active_library

    root = tmp_path / "package"
    shutil.copytree(BASELINE, root)
    (root / "library").chmod(0o755)
    for suffix in (".txt", ".spec.txt"):
        old = root / "library" / f"dil_4{suffix}"
        text = (
            old.read_text()
            .replace("dil_4", "custom_item")
            .replace("must_not_share", "private_list")
        )
        old.unlink()
        (root / "library" / f"custom_item{suffix}").write_text(text)
    facts = {"private_list": [dict(id="N1")]}
    assert active_library(facts, root) == ("custom_item",)
    _, prompts, _ = load_prompts(root, facts=facts)
    assert "dil_unshared_removals" in prompts["diligence"]["schema"]["properties"]
    assert (
        "custom_item"
        in prompts["diligence"]["schema"]["properties"]["cannot_assess_items"]["items"][
            "properties"
        ]["item"]["enum"]
    )


@pytest.mark.parametrize("problem", [None, "missing", "unused"])
def test_prompt_only_library_validates_all_blocks(tmp_path, problem):
    from aiw_scoring.step_library_v6 import assemble

    library = tmp_path / "library"
    library.mkdir()
    (library / "extra.txt").write_text("=== P1 extra ===\nadded\n=== end ===\n")
    row = 'P1 extra | demo.txt | insert after | "anchor"\n'
    if problem == "missing":
        row = row.replace("P1", "P2")
    elif problem == "unused":
        row = ""
    (library / "extra.spec.txt").write_text(
        'active when facts["enabled"] is a non-empty list\n' + row
    )
    if problem:
        error = "library_block_missing" if problem == "missing" else "library_block_unused"
        with pytest.raises(ValueError, match=error):
            assemble({"demo.txt": b"anchor\n"}, {"enabled": [1]}, tmp_path)
    else:
        assert assemble({"demo.txt": b"anchor\n"}, {"enabled": [1]}, tmp_path) == {
            "demo.txt": b"anchor\nadded\n"
        }


@pytest.mark.parametrize("line", ["description", "required", "properties", "cannot_assess_items"])
def test_library_schema_missing_line_has_named_error(tmp_path, line):
    root = tmp_path / "package"
    shutil.copytree(BASELINE, root)
    path = root / "library/dil_4.spec.txt"
    path.chmod(0o644)
    path.write_text(
        "\n".join(s for s in path.read_text().splitlines() if not s.startswith(f"- {line}"))
    )
    with pytest.raises(ValueError, match="library_schema_missing_line"):
        load_prompts(root, facts=ACTIVE)
