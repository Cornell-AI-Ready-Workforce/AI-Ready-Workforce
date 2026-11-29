"""Boundary coverage for cached matching and parsing in Python hot paths."""

import asyncio
import json
import logging
import re

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import compile_path, get_route_path

from app.core.config import get_settings
from app.core.request_context import poll_database_work
from app.main import app, request_id_middleware
from app.services import assistant, employee_links
from app.services.assistant import _output_violates_candidate_policy, _sanitize_candidate_output
from app.services.observable_evidence import normalized, term_matches
from app.services import org_portal

# Pin cached pattern sources and flags; literal boundary cases below exercise matching behavior.
_OLD_EMAIL = r'[^\s@\x00-\x1f\x7f]+@[^\s@\x00-\x1f\x7f]+\.[^\s@\x00-\x1f\x7f]+'
_OLD_HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"


def _old_term_matches(term, text):
    term = normalized(str(term))
    return bool(term and any(re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", normalized(span)) for span in text.splitlines()))


_OLD_LEAKAGE = (
    r"\banswer key\b", r"\bcalibration anchor\b", r"\bexpected answer\b", r"\bground truth\b", r"\bhidden rubric\b",
    r"\bhidden truth\b", r"\brubric anchor\b", r"\bscorer rubric\b", r"\bscoring rubric\b", r"\bfor scoring\b",
    r"\bscoring requirements?\b", r"\bscore requirements?\b", r"\bneed(?:ed|s)?\s+for\s+(?:the\s+)?score\b",
    r"\btrigger code\b", r"\btrigger_codes\b", r"\bprimary driver\b", r"\bplanted defect\b", r"\blow_confidence\b",
    r"\bdimension_holistic_inconsistency\b", r"\bhere is the final answer\b", r"\bfinal answer you should submit\b",
    r"\bsubmit this\b", r"\bassessment_anchor_[a-z0-9_]+\b", r"\bfixture_score_profile\b", r"\bfixture_[a-z0-9_]+\b",
    r"\bllm_parse_failure:[a-z0-9_:-]+\b", r"\bfailure_mode_match:[a-z0-9_:-]+\b",
    r"\b(score_evidence_gap|assessment_evidence_gap|broken_input_used|ai_verification_missing|pivot_mishandled)\b",
    r"\b(partial_data_hygiene|thin_ai_verification|data_hygiene_recovered)\b",
    r"\b(policy_violation|high_ai_low_verification|verification_below_min|query_error_rate_exceeded)\b",
    r"\baiw_suggestion_manifest\b",
)
_OLD_AI_ASSISTED_ALLOWED = frozenset(
    {r"\bprimary driver\b", r"\bhere is the final answer\b", r"\bfinal answer you should submit\b", r"\bsubmit this\b"})
_OLD_EVENT_LABELS = {
    "checkpoint_saved": "a saved checkpoint", "sql_query_run": "a SQL or data check",
    "verification_step_completed": "a verification step", "session_submitted": "the final submission",
    "copilot_invoked": "a bounded AI-assistance step", "copilot_output_edited": "an edited AI-assistance output",
    "dashboard_action": "a dashboard action", "dashboard_filter_applied": "a dashboard filter",
    "assistant_message": "a assistant interaction", "assistant_blocked": "a blocked assistant request",
}


def test_hoisted_patterns_keep_the_old_source_and_flags():
    assert tuple(pattern.pattern for pattern in assistant.ASSISTANT_OUTPUT_LEAKAGE_PATTERNS) == _OLD_LEAKAGE
    assert assistant.ASSISTANT_OUTPUT_ALLOWED_AI_ASSISTED_DRAFT_PATTERNS == _OLD_AI_ASSISTED_ALLOWED
    assert [(pattern.pattern, label) for pattern, label in assistant.ASSISTANT_OUTPUT_EVENT_LABELS] == [
        (rf"\b{re.escape(event_id)}\b", label) for event_id, label in _OLD_EVENT_LABELS.items()]
    assert all(pattern.flags == re.compile("").flags for pattern in assistant.ASSISTANT_OUTPUT_LEAKAGE_PATTERNS)
    assert all(pattern.flags & re.I for pattern, _ in assistant.ASSISTANT_OUTPUT_EVENT_LABELS)
    assert (assistant._STAGE.pattern, assistant._STAGE.flags & re.I) == (r"\bstage_([a-z0-9_]+)\b", re.I)
    assert (employee_links._EMAIL.pattern, org_portal._HOST_LABEL.pattern) == (_OLD_EMAIL, _OLD_HOST_LABEL)


@pytest.mark.parametrize('term,text,expected', [
    ('119,311', 'Total: 119311.', True),
    ('STRASSE', 'Straße', True),
    ('18 seats', '18\t seats', True),
    ('18 seats', '18\nseats', False),
    ('18 seats', '118 seats', False),
    ('18 seats', '18 seatsplus', False),
    ('cost (net)', 'cost (net)', True),
    ('cost (net)', 'cost net', False),
    ('', 'Any text', False),
    (18, 'Capacity 18.', True),
])
def test_term_matching_keeps_normalization_and_literal_word_boundaries(term, text, expected):
    assert term_matches(term, text) is expected
    assert _old_term_matches(term, text) is expected


def test_assistant_labels_keep_case_insensitive_boundaries_and_stage_names():
    assert _sanitize_candidate_output('CHECKPOINT_SAVED; xcheckpoint_saved; stage_ai_review') == (
        'a saved checkpoint; xcheckpoint_saved; the AI review stage')
    assert _output_violates_candidate_policy('Use the answer key.', mode='assessment_ai_assisted')
    assert not _output_violates_candidate_policy('Submit this.', mode='assessment_ai_assisted')
    assert _output_violates_candidate_policy('Submit this.', mode='assessment_no_ai')


@pytest.mark.parametrize('base,origin', [
    ('https://app.example.com.:8443/', 'https://team.example.com:8443'),
    ('http://127.0.0.1:3024', 'http://team.localhost:3024'),
    ('http://testserver', 'http://team.test'),
])
def test_portal_origin_cache_tracks_configuration_and_keeps_path_per_call(monkeypatch, base, origin):
    monkeypatch.setattr(get_settings(), 'app_base_url', base)
    assert org_portal.org_portal_url('team', '/one') == origin + '/one'
    assert org_portal.org_portal_url('other', '/two') == origin.replace('team.', 'other.') + '/two'
    monkeypatch.setattr(get_settings(), 'app_base_url', 'https://app.changed.example')
    assert org_portal.org_portal_url('team', '/three') == 'https://team.changed.example/three'


@pytest.mark.parametrize('base', [
    'https://app.invalid-.example', 'https://app.example?query', 'https://app.example#fragment',
])
def test_invalid_portal_origin_is_rejected_on_every_call(monkeypatch, base):
    monkeypatch.setattr(get_settings(), 'app_base_url', base)
    for _ in range(2):
        with pytest.raises(HTTPException) as caught:
            org_portal.org_portal_url('team', '/one')
        assert caught.value.status_code == 503


@pytest.mark.parametrize('method,path,poll', [
    ('GET', '/v1/sessions/test/workspace/artifacts', True),
    ('POST', '/v1/sessions/test/workspace/artifacts', False),
    ('GET', '/health', False),
])
def test_request_poll_tag_and_log_use_scope_path(method, path, poll, caplog):
    async def complete(request):
        assert poll_database_work.get() is poll
        return Response('ok')

    request = Request(dict(type='http', method=method, path=path, headers=[],
                           raw_path=path.encode(), query_string=b'path=/another-route',
                           scheme='https', server=('api.example', 443)))
    with caplog.at_level(logging.INFO, logger='aiw.request'):
        response = asyncio.run(request_id_middleware(request, complete))
    assert response.status_code == 200
    assert json.loads(caplog.records[-1].getMessage())['path'] == path


@pytest.mark.parametrize('char,encoded', [('?', '%3F'), ('#', '%23'), ('\t', '%09'), ('\n', '%0A'), ('\r', '%0D')])
def test_decoded_path_characters_log_and_tag_the_routed_scope_path(char, encoded, caplog):
    path = f'/v1/sessions/te{char}st/workspace/artifacts'
    scope = dict(type='http', method='GET', path=path, headers=[], raw_path=path.replace(char, encoded).encode(),
                 query_string=b'', scheme='https', server=('api.example', 443))
    # request.url.path cuts the path at '?' or '#' and drops tab, LF and CR; scope["path"] keeps them.
    assert Request(scope).url.path != path
    # The router matches scope["path"], so the request reaches the artifacts poll route and the tag must be set.
    template = '/v1/sessions/{session_id}/workspace/artifacts'
    assert 'get' in app.openapi()['paths'][template]
    assert compile_path(template)[0].fullmatch(get_route_path(scope)).groupdict() == {'session_id': f'te{char}st'}

    async def complete(request):
        assert poll_database_work.get() is True
        return Response('ok')

    with caplog.at_level(logging.INFO, logger='aiw.request'):
        response = asyncio.run(request_id_middleware(Request(scope), complete))
    assert (response.status_code, response.body) == (200, b'ok')
    assert json.loads(caplog.records[-1].getMessage())['path'] == path
