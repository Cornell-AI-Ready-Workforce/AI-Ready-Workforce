"""Run the real change compiler with fixed workspace reads and no database."""

from contextlib import contextmanager

from app.content.formats.output_html_v1 import shared_parses
from app.services import candidate_workspace_change_compilers as compilers
from app.services import candidate_workspace_write_compiler as write_compiler
from output_html_helpers import doc


@contextmanager
def compiler_workspace(monkeypatch, *, mode='output_html_v1', existing=False):
    before = doc('<p data-id="p">Before</p>')
    artifact = {'artifact_id': 'artifact', 'artifact_type': 'html', 'title': 'plan.html', 'status': 'draft',
                'latest_revision_id': 'revision', 'latest_revision': {'content': before,
                'metadata': {'path': 'outputs/plan.html', 'content_mode': mode}}}
    monkeypatch.setattr(compilers.workspace_service, 'list_artifacts', lambda _: [artifact] if existing else [])
    monkeypatch.setattr(write_compiler, 'new_html_file', lambda _session, _path, content: (mode, content))
    with shared_parses():
        yield before


def compile_write(body, **fields):
    return compilers.compile_write_changeset('session', {'summary': 'Edit', 'rationale': 'Requested',
        'files': [{'path': 'outputs/plan.html', 'content': body, **fields}]})
