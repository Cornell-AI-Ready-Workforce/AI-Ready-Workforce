"""Generated Form B packs keep output_html_v1 and source_html_v1 materials valid."""

from __future__ import annotations

from types import SimpleNamespace

from justhtml import JustHTML
import pytest

from app.content.source_html_rules import SourceHTMLValidationError
from app.core.deck_html import flatten_text
from app.core.output_html import canonicalize_output, parse_output
from app.core.source_html import check_source_stamp, extract_source_text, validate_source_html
from app.repositories.runtime import case_repository, source_pack_repository
from app.services.generate_job_materials import (
    _form_b_digits,
    _form_b_text,
    _generated_form_b_content,
    _materialize_generated_attempt_flow,
)
from helpers import create_candidate_workspace_family
from html_format_helpers import DECK, DOCUMENT, EMAIL, SOURCE, stamped_source_metadata


def _code(content: str) -> list[tuple[str, dict, str]]:
    """Every element with its attributes, and the text of each style and non-data script."""
    stack, found = [JustHTML(content, sanitize=False, scripting_enabled=True).root], []
    while stack:
        node = stack.pop()
        if node.name in ("script", "style") and "data-source-data" not in (node.attrs or {}):
            found.append((node.name, dict(node.attrs or {}), "".join(child.data for child in node.children)))
        elif node.name[0] not in "#!":
            found.append((node.name, dict(node.attrs or {}), ""))
        stack.extend(reversed(node.children or []))
    return found


def _numbers(value, change):
    if isinstance(value, dict):
        return {key: _numbers(item, change) for key, item in value.items()}
    if isinstance(value, list):
        return [_numbers(item, change) for item in value]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return change(value)
    return value


def _rotated(number: int | float) -> int | float:
    sign, text = ("-", repr(number)[1:]) if number < 0 else ("", repr(number))
    integer, _, rest = _form_b_digits(text).partition(".")
    return type(number)(f"{sign}{integer.lstrip('0') or '0'}{'.' + rest if rest else ''}")


def test_source_form_b_changes_reader_text_and_data_numbers_and_keeps_code():
    changed = _generated_form_b_content(SOURCE, material_index=0, content_mode="source_html_v1")
    validate_source_html(changed)
    before, after = extract_source_text(SOURCE), extract_source_text(changed)
    framing, _, text = after["text"].partition("\n\n")
    assert framing.startswith("Near-transfer Form B synthetic record. Reference date: 2031-09-10.")
    assert (after["title"], text) == (_form_b_text(before["title"]), _form_b_text(before["text"]))
    assert after["data"] == [{"name": block["name"], "value": _numbers(block["value"], _rotated)}
                             for block in before["data"]]
    body_start = [name for name, _, _ in _code(changed)].index("body")
    assert _code(changed)[body_start + 1][0] == "p"
    assert _code(changed)[:body_start + 1] + _code(changed)[body_start + 2:] == _code(SOURCE)


@pytest.mark.parametrize("content", [DOCUMENT, EMAIL, DECK.replace("West", "customer West")])
def test_output_form_b_stays_canonical_and_adds_no_framing(content):
    changed = _generated_form_b_content(content, material_index=1, content_mode="output_html_v1")
    assert canonicalize_output(changed).decode("utf-8") == changed
    before, after = (parse_output(body) for body in (content, changed))
    assert [element.attrib for element in after.iter()] == [element.attrib for element in before.iter()]
    assert ([flatten_text(element) for element in after.xpath("//*[@data-id] | //title")]
            == [_form_b_text(flatten_text(element)) for element in before.xpath("//*[@data-id] | //title")])
    assert after.findtext(".//style") == before.findtext(".//style") and "Near-transfer" not in changed


def test_form_b_pack_drops_the_source_stamp_and_keeps_markdown_framing():
    family = create_candidate_workspace_family()
    pack = source_pack_repository.get_pack(case_repository.case_for_task_family(family.id).source_pack_id)
    output = {"content_mode": "output_html_v1", "artifact_type": "html", "path": "outputs/plan.html"}
    materials = {material.id: material for material in pack.materials}
    materials["source_evidence"] = materials["source_evidence"].model_copy(update={
        "content": SOURCE, "metadata": stamped_source_metadata(candidate_visible=True, path="sources/dash.html")})
    materials["action_plan"] = materials["action_plan"].model_copy(update={
        "content": DOCUMENT, "metadata": {**materials["action_plan"].metadata, **output}})
    baseline = pack.model_copy(update={"materials": list(materials.values())})
    generated = SimpleNamespace(
        task_family=family.model_copy(update={"variants": family.variants * 2}),
        rubric=SimpleNamespace(id=family.rubric_id))
    job = SimpleNamespace(request_payload={"flow_config": {"attempt_mode": "two_attempt", "attempts": [
        {"key": "attempt_1", "pack_variant": "control", "rubric_behavior": "baseline"},
        {"key": "attempt_2", "pack_variant": "form_b", "rubric_behavior": "baseline"}]}})

    flow = _materialize_generated_attempt_flow(job=job, generated=generated, baseline_pack=baseline,
                                               material_formats="html_v1")
    form_b = {material.id: material for material in source_pack_repository.get_pack(
        flow.task_family.flow_config.attempts[1].source_pack_id).materials}

    source = form_b["source_evidence"]
    assert "source_checked_sha256" not in source.metadata and source.metadata["near_transfer_form"] is True
    validate_source_html(source.content)
    with pytest.raises(SourceHTMLValidationError) as unchecked:
        check_source_stamp(source.content, source.metadata)
    assert unchecked.value.rule == "source_unchecked"
    assert canonicalize_output(form_b["action_plan"].content).decode("utf-8") == form_b["action_plan"].content
    assert form_b["stakeholder_note"].content.startswith("Near-transfer Form B synthetic record.")
    # The new transfer brief follows the family's material formats, stamped because it has no script.
    brief = form_b["generated_transfer_brief_2"]
    assert brief.metadata["content_mode"] == "source_html_v1"
    check_source_stamp(brief.content, brief.metadata)
    assert "source_checked_sha256" in materials["source_evidence"].metadata
