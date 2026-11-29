import pytest
from fastapi import HTTPException

from app.services.scenario_bundle_rules import bundle_diff, canonical_bytes, digest, reject_bundle_managed


def _bundle(**overrides):
    bundle = {
        'manifest': {'name': 'Queue triage', 'flow_config': {'attempts': [{'key': 'attempt_1'}]}},
        'publish': {'approver_note': 'ok', 'validity_review': {'ai_use_policy': 'Check every claim.'},
                    'governance_policy': {'integrity_ai_accommodation_policy': 'Hidden truth stays reviewer-only.'}},
        'materials': {'attempt_1': [
            {'id': 'queue', 'file': 'inputs/queue.csv', 'title': 'inputs/queue.csv', 'content': 'case,owner\nCS-10,Ana\n', 'metadata': {'b': 1, 'a': 2}},
            {'id': 'ai_use_policy', 'file': 'policy/ai_use_policy.md', 'title': 'policy/ai_use_policy.md', 'content': 'Use the assistant.', 'metadata': {}},
        ]},
    }
    bundle.update(overrides)
    return bundle


def test_canonical_form_sorts_object_keys_and_keeps_array_order():
    assert canonical_bytes({'b': [2, 1], 'a': 'é'}) == '{"a":"é","b":[2,1]}'.encode()
    assert digest({'b': 1, 'a': 2}) == digest({'a': 2, 'b': 1})
    assert digest({'a': [1, 2]}) != digest({'a': [2, 1]})


@pytest.mark.parametrize('value, detail', [
    ({'text': 'a\ud800b'}, 'lone surrogate'),
    ({'number': float('nan')}, 'finite'),
    ({'text': 'a\x00b'}, 'NUL'),
    ({'key\x00': 'a'}, 'NUL'),
])
def test_canonical_form_refuses_text_the_store_cannot_hold(value, detail):
    with pytest.raises(HTTPException) as caught:
        digest(value)
    assert caught.value.status_code == 422
    assert caught.value.detail['error_code'] == 'bundle_invalid'
    assert detail in caught.value.detail['detail']


def test_diff_names_changes_without_content():
    old = _bundle()
    new = _bundle()
    new['manifest']['name'] = 'Queue triage v2'
    new['manifest']['examples'] = ['secret example text']
    new['publish']['approver_note'] = 'second review'
    queue = new['materials']['attempt_1'][0]
    queue['content'] = 'case,owner\nCS-11,Bo\n'
    new['materials']['attempt_1'].append({'id': 'memo', 'file': 'templates/memo.md', 'title': 'templates/memo.md', 'content': 'Draft', 'metadata': {}})
    diff = bundle_diff(old, new)
    assert diff == [
        {'section': 'manifest', 'path': 'examples', 'change': 'added'},
        {'section': 'manifest', 'path': 'name', 'change': 'changed'},
        {'section': 'publish', 'path': 'approver_note', 'change': 'changed'},
        {'section': 'materials', 'path': 'attempt_1/memo', 'change': 'added'},
        {'section': 'materials', 'path': 'attempt_1/queue', 'change': 'changed'},
    ]
    assert 'CS-11' not in repr(diff) and 'secret' not in repr(diff)


def test_diff_reports_reorder_publish_toggle_and_ignores_key_order():
    old = _bundle()
    new = _bundle(publish=None)
    new['materials']['attempt_1'].reverse()
    new['materials']['attempt_1'][1]['metadata'] = {'a': 2, 'b': 1}
    assert bundle_diff(old, new) == [
        {'section': 'publish', 'path': '', 'change': 'removed'},
        {'section': 'materials', 'path': 'attempt_1', 'change': 'reordered'},
    ]
    assert bundle_diff(new, old)[0] == {'section': 'publish', 'path': '', 'change': 'added'}


def test_managed_marker_applies_only_in_its_own_tenant():
    diagnostics = {'scenario_bundle': {'tenant_id': 'library', 'version': 1, 'digest': 'x'}}
    reject_bundle_managed(diagnostics, 'customer')
    reject_bundle_managed({}, 'library')
    reject_bundle_managed(None, 'library')
    with pytest.raises(HTTPException) as caught:
        reject_bundle_managed(diagnostics, 'library')
    assert (caught.value.status_code, caught.value.detail['error_code']) == (409, 'scenario_bundle_managed')
