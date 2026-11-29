"""Layout ownership checks at new bundle authoring boundaries only."""

from pathlib import Path

from justhtml import Element, JustHTML

from app.content.source_html_rules import SourceHTMLValidationError
from app.core.source_html import check_authored_source_profile


def check_authored_material_profile(content: str, metadata: dict, label: str) -> None:
    mode = metadata.get('content_mode')
    if mode not in ('source_html_v1', 'output_html_v1'):
        return
    if mode == 'source_html_v1':
        try:
            check_authored_source_profile(content)
        except SourceHTMLValidationError as exc:
            raise ValueError(f'{exc.rule}: {label}') from exc
    document = JustHTML(content, sanitize=False, scripting_enabled=True, iframe_srcdoc=True).root
    root = next(child for child in document.children if isinstance(child, Element) and child.name == 'html')
    profile = root.attrs.get('data-profile')
    if profile is None:
        return
    # S4 leaves deck layout frozen. Only its platform template stylesheet is allowed at push.
    deck_style = None
    if mode == 'output_html_v1' and profile == 'deck':
        template = Path(__file__).resolve().parents[1] / 'resources/output_templates/deck.html'
        deck_style = JustHTML(template.read_text(), sanitize=False).root.query('style')[0].to_text(strip=False)
    for node in [root, *root.query('*')]:
        if ('style' in node.attrs or 'class' in node.attrs
                or (node.name == 'style' and (deck_style is None or node.to_text(strip=False) != deck_style))):
            raise ValueError(f'profile_author_css: {label}')
