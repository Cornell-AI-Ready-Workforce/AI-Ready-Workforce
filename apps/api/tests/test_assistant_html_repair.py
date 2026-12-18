"""Mechanical repair is confined to inline output HTML write compilation."""

import base64
from unittest.mock import patch

import pytest

from app.content.formats import canonical_write
from app.content.formats.refusals import output_refusal_fields
from app.core import output_html
from app.core.output_html import canonicalize_output, parse_output
from app.services.candidate_workspace_change_compiler_support import _canonical_content as canonical_content
from app.services import candidate_workspace_write_compiler as write_compiler
from app.services import candidate_workspace_change_compilers as compilers
from app.services.candidate_workspace_change_errors import CandidateWorkspaceChangeCompilerError
from output_html_helpers import doc
from output_repair_helpers import compiler_workspace, compile_write

FAULTS = '<section data-id="stray"><ul><li><code>Value</code></li></ul></section>'


@pytest.mark.parametrize('existing', [False, True])
def test_inline_writes_repair_before_validation_and_canonical_storage(monkeypatch, existing, caplog):
    caplog.set_level('DEBUG')
    with compiler_workspace(monkeypatch, existing=existing), \
            patch.object(output_html, 'validate_output', wraps=output_html.validate_output) as validations:
        fields = {"base_revision_id": "revision"} if existing else {}
        compiled = compile_write(doc(FAULTS), **fields)
    # An update also reads the previous body's preview; the new body validates once.
    assert validations.call_count == (2 if existing else 1)
    body = compiled.operations[0]['operation_payload']['content']
    assert '<code' not in body and 'data-id="stray"' not in body
    assert canonicalize_output(body).decode() == body
    assert parse_output(body).find('.//li').get('data-id')
    assert list(compiled.repairs) == [
        {'rule': 'forbidden_element', 'count': 1}, {'rule': 'structural_id', 'count': 1},
        {'rule': 'missing_id', 'count': 1},
    ]
    assert not caplog.records


def test_remaining_refusal_and_later_rules_come_from_the_repaired_body(monkeypatch, caplog):
    caplog.set_level('DEBUG')
    body = doc(FAULTS + '<p data-id="p" onclick="x">Bad</p>', '.cards{display:grid}')
    with compiler_workspace(monkeypatch), pytest.raises(CandidateWorkspaceChangeCompilerError) as caught:
        compile_write(body)
    fields = output_refusal_fields(caught.value)
    assert fields['rule'] == 'css_reorder'
    assert [item['rule'] for item in fields['violations']] == ['event_attribute']
    assert not caplog.records


def test_low_contrast_css_still_refuses_after_mechanical_repairs(monkeypatch):
    body = doc(FAULTS, 'p{color:var(--doc-fg);background:var(--doc-fg)}')
    with compiler_workspace(monkeypatch), pytest.raises(CandidateWorkspaceChangeCompilerError) as caught:
        compile_write(body)
    fields = output_refusal_fields(caught.value)
    assert fields['rule'] == 'css_same_color'
    assert fields['violations'] == []


def test_raw_source_guard_still_refuses_duplicate_attributes(monkeypatch):
    body = doc('<p data-id="p"><code class="a" class="b">Value</code></p>')
    with compiler_workspace(monkeypatch), pytest.raises(CandidateWorkspaceChangeCompilerError) as caught:
        compile_write(body)
    assert output_refusal_fields(caught.value)['rule'] == 'duplicate_attribute'


@pytest.mark.parametrize('tag', ['b', 'i', 'pre', 'h5'])
def test_other_forbidden_elements_are_never_repaired(monkeypatch, tag):
    body = doc(f'<{tag}><code>Value</code></{tag}>')
    with pytest.raises(CandidateWorkspaceChangeCompilerError) as original:
        canonical_content(body, {'content_mode': 'output_html_v1'})
    with compiler_workspace(monkeypatch), pytest.raises(CandidateWorkspaceChangeCompilerError) as caught:
        compile_write(body)
    fields = output_refusal_fields(caught.value)
    assert fields['rule'] == 'forbidden_element'
    assert fields['rule_detail'] == tag
    assert str(caught.value) == str(original.value)
    assert fields == output_refusal_fields(original.value)


@pytest.mark.parametrize('id_body,rule', [
    ('<p data-id="Bad">X</p>', 'invalid_id'),
    ('<p data-id="same">X</p><p data-id="same">Y</p>', 'duplicate_id'),
])
def test_invalid_and_duplicate_ids_still_refuse(monkeypatch, id_body, rule):
    with compiler_workspace(monkeypatch), pytest.raises(CandidateWorkspaceChangeCompilerError) as caught:
        compile_write(doc(id_body))
    assert output_refusal_fields(caught.value)['rule'] == rule


def test_clean_write_keeps_bytes_and_one_parse_and_validation(monkeypatch):
    body = canonicalize_output(doc('<p data-id="p">After</p>')).decode()
    with compiler_workspace(monkeypatch), patch.object(output_html, '_parse', wraps=output_html._parse) as parses, \
            patch.object(output_html, 'validate_output', wraps=output_html.validate_output) as validations:
        compiled = compile_write(body)
    assert compiled.operations[0]['operation_payload']['content'] == body
    assert compiled.repairs == ()
    assert parses.call_count == validations.call_count == 1


@pytest.mark.parametrize('tool', ['edit', 'patch'])
def test_edit_and_patch_keep_their_refusal(monkeypatch, tool):
    with compiler_workspace(monkeypatch, existing=True) as before:
        file = {'path': 'outputs/plan.html', 'base_revision_id': 'revision'}
        replacement = {'old_text': before, 'new_text': doc(FAULTS)}
        arguments = {'summary': 'Edit', 'rationale': 'Requested'}
        arguments['changes' if tool == 'edit' else 'files'] = [
            {**file, **replacement} if tool == 'edit' else {**file, 'hunks': [replacement]}]
        with pytest.raises(CandidateWorkspaceChangeCompilerError, match='output_contract_violation:structural_id'):
            getattr(compilers, f'compile_{tool}_changeset')('session', arguments)


def test_staged_write_keeps_its_refusal(monkeypatch):
    body = doc(FAULTS)
    staged = {'content': {'data': base64.b64encode(body.encode()).decode()}, 'metadata': {'size_bytes': len(body)}}
    with compiler_workspace(monkeypatch):
        monkeypatch.setattr(write_compiler, '_visible_staged_output', lambda *args, **kwargs: staged)
        monkeypatch.setattr(write_compiler, 'staged_html_mode', lambda *args: 'output_html_v1')
        with pytest.raises(CandidateWorkspaceChangeCompilerError, match='output_contract_violation:structural_id'):
            compilers.compile_write_changeset('session', {'summary': 'Edit', 'rationale': 'Requested',
                'files': [{'path': 'outputs/plan.html', 'staged_output_id': 'staged'}]})


@pytest.mark.parametrize('mode', ['deck_html_v1', 'source_html_v1'])
def test_other_formats_keep_their_original_result(monkeypatch, mode):
    body = doc(FAULTS)
    with pytest.raises(CandidateWorkspaceChangeCompilerError) as original:
        canonical_content(body, {'content_mode': mode})
    with compiler_workspace(monkeypatch, mode=mode), pytest.raises(CandidateWorkspaceChangeCompilerError) as caught:
        compile_write(body)
    assert type(caught.value) is type(original.value)
    assert caught.value.args == original.value.args
    assert output_refusal_fields(caught.value) == output_refusal_fields(original.value)


def test_document_format_refuses_a_write_before_repair(monkeypatch):
    body = doc(FAULTS)
    with compiler_workspace(monkeypatch, mode='document_v1'), pytest.raises(
        CandidateWorkspaceChangeCompilerError, match='^format_retired$',
    ):
        compile_write(body)


def test_repaired_write_cannot_make_the_original_valid_on_an_excluded_path(monkeypatch):
    from app.content.formats.output_html_v1 import OutputContentError

    body = doc(FAULTS)
    with compiler_workspace(monkeypatch):
        compile_write(body)
        with pytest.raises(OutputContentError, match='structural_id'):
            canonical_write(body, {'content_mode': 'output_html_v1'})


def test_reads_do_not_repair():
    with pytest.raises(output_html.OutputHTMLValidationError, match='structural_id'):
        parse_output(doc(FAULTS))


def test_authored_materials_do_not_repair():
    from app.services.scenario_materials import authored_material_content

    with pytest.raises(ValueError, match='structural_id'):
        authored_material_content(doc(FAULTS), {'content_mode': 'output_html_v1'}, 'Fixture')


def test_material_conversion_keeps_its_existing_not_applicable_result():
    from app.content.material_conversion import convert_material

    with pytest.raises(ValueError, match='material_conversion_not_applicable:fixture'):
        convert_material('fixture', 'Fixture', doc(FAULTS), {'content_mode': 'output_html_v1'})


def test_a_batch_adds_counts_in_rule_order_across_files(monkeypatch):
    with compiler_workspace(monkeypatch):
        compiled = compilers.compile_write_changeset('session', {'summary': 'Edit', 'rationale': 'Requested', 'files': [
            {'path': 'outputs/a.html', 'content': doc('<p>First</p>')},
            {'path': 'outputs/b.html', 'content': doc('<p data-id="p"><code>x</code><code>y</code></p>')},
        ]})
    assert list(compiled.repairs) == [{'rule': 'forbidden_element', 'count': 2}, {'rule': 'missing_id', 'count': 1}]
