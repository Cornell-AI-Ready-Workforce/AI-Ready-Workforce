from __future__ import annotations

import re

from typing import NoReturn

from lxml import html

MAX_BYTES = 32768
MAX_OPS = 200
# Unicode 16.0.0 DerivedCoreProperties.txt, Default_Ignorable_Code_Point.
# https://www.unicode.org/Public/16.0.0/ucd/DerivedCoreProperties.txt
DEFAULT_IGNORABLE_CODE_POINT_RANGES = (
    (0x00ad, 0x00ad), (0x034f, 0x034f), (0x061c, 0x061c),
    (0x115f, 0x1160), (0x17b4, 0x17b5), (0x180b, 0x180f),
    (0x200b, 0x200f), (0x202a, 0x202e), (0x2060, 0x206f),
    (0x3164, 0x3164), (0xfe00, 0xfe0f), (0xfeff, 0xfeff),
    (0xffa0, 0xffa0), (0xfff0, 0xfff8), (0x1bca0, 0x1bca3),
    (0x1d173, 0x1d17a), (0xe0000, 0xe0fff),
)
TEXT_TAGS = frozenset({'h1', 'h2', 'h3', 'p', 'li', 'td', 'th', 'figcaption', 'aside'})
WRAPPER_TAGS = frozenset({'div', 'table', 'thead', 'tbody', 'tr', 'ul', 'ol', 'figure'})
INLINE_TAGS = frozenset({'strong', 'em', 'br', 'a'})
VOID_TAGS = frozenset({'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'})
FORBIDDEN_TAGS = frozenset({
    'script', 'iframe', 'object', 'embed', 'form', 'link', 'img', 'svg',
    'video', 'audio', 'input', 'button', 'template', 'slot', 'base',
})
ALLOWED_TAGS = TEXT_TAGS | WRAPPER_TAGS | INLINE_TAGS | {'html', 'head', 'body', 'meta', 'title', 'style', 'main', 'section'}
LAYOUTS = frozenset({'title', 'bullets', 'two-column', 'table', 'image'})
ID_PATTERN = re.compile(r'[a-z0-9][a-z0-9-]{0,63}\Z')
TOKEN_PATTERN = re.compile(r'--deck-[\w-]+\Z')
FONT_PROPERTIES = {'family': 'font-family', 'size': 'font-size', 'weight': 'font-weight'}
FONT_TOKEN_PREFIXES = {'font-family': '--deck-font-', 'font-size': '--deck-size-', 'font-weight': '--deck-weight-'}
ATTRIBUTES = {
    'html': {'lang', 'data-deck-version'}, 'meta': {'charset'}, 'main': {'data-deck'},
    'section': {'data-slide', 'data-id', 'data-layout'}, 'a': {'href'},
    **{tag: {'data-id', 'style'} for tag in TEXT_TAGS},
    'aside': {'data-id', 'style', 'data-notes'},
    'td': {'data-id', 'style', 'colspan', 'rowspan'},
    'th': {'data-id', 'style', 'colspan', 'rowspan'},
}
FLOW_TAGS = {'h1', 'h2', 'h3', 'p', 'div', 'ul', 'ol', 'table', 'figure'}
CHILD_TAGS = {
    'main': {'section'}, 'section': FLOW_TAGS | {'aside'}, 'div': FLOW_TAGS,
    'ul': {'li'}, 'ol': {'li'}, 'table': {'thead', 'tbody', 'tr'},
    'thead': {'tr'}, 'tbody': {'tr'}, 'tr': {'td', 'th'}, 'figure': {'figcaption'},
    **{tag: INLINE_TAGS for tag in TEXT_TAGS | INLINE_TAGS},
}
OP_FIELDS = {
    'set_text': {'kind', 'id', 'html', 'expected_text'},
    'set_font': {'kind', 'id', *FONT_PROPERTIES},
    'insert_sibling': {'kind', 'after_id', 'new_id', 'html'},
    'delete_element': {'kind', 'id'},
}


# Deck editor messages, copied verbatim and checked by a cross-language parity test.
REFUSAL_MESSAGES = {
    'charset': 'The deck must stay in UTF-8. Cancel the change and try again.',
    'color_token': 'The deck color must be a plain color code, such as #1f6f5c. Cancel the change and try again.',
    'content_model': 'This change puts an element where the deck doesn’t allow it.',
    'control_character': 'This change contains hidden control characters. Delete the pasted text and type it instead.',
    'css_attr': 'This change adds text through a style, which the deck doesn’t allow. Cancel the change and try again.',
    'css_content': 'This change adds text through a style, which the deck doesn’t allow. Cancel the change and try again.',
    'css_counter': 'This change adds text through a style, which the deck doesn’t allow. Cancel the change and try again.',
    'css_declaration': 'This change adds a style the deck can’t read.',
    'css_display_none': 'This change hides text on the slide. Cancel the change and try again.',
    'css_font_size_zero': 'This change shrinks text to zero size. Cancel the change and try again.',
    'css_off_canvas': 'This change moves text off the slide. Cancel the change and try again.',
    'css_same_color': 'This change makes text the same color as its background. Cancel the change and try again.',
    'css_visibility_hidden': 'This change hides text on the slide. Cancel the change and try again.',
    'css_zero_size': 'This change shrinks text to zero size. Cancel the change and try again.',
    'deck_root': 'The deck’s frame is missing. Cancel the change and try again.',
    'deck_version': 'This deck’s version isn’t one the editor can save.',
    'document_siblings': 'This change adds content outside the deck.',
    'document_structure': 'This change breaks the deck’s page structure. Cancel the change and try again.',
    'duplicate_attribute': 'An element in this change repeats a setting.',
    'duplicate_id': 'Two elements in this change share the same id.',
    'element_placement': 'This change places text outside a text element.',
    'element_scope': 'The assistant’s change edits text outside the part you selected. Ask again about that part only.',
    'event_attribute': 'This change adds a script trigger, which the deck doesn’t allow.',
    'expected_text': 'The text you edited no longer matches the saved deck. Cancel the change, then edit it again.',
    'external_source': 'This change loads an external file, which the deck doesn’t allow.',
    'file_size': 'The deck is larger than the allowed size of 32 KB. Shorten the text.',
    'font_style': 'This change sets a font the deck’s controls don’t offer. Use the font controls.',
    'forbidden_attribute': 'This change adds a setting the deck doesn’t allow.',
    'forbidden_element': 'This change adds an element the deck doesn’t allow.',
    'head_structure': 'This change alters the deck’s header. Cancel the change and try again.',
    'html_input': 'This change contains characters the deck can’t store. Delete the pasted text and type it instead.',
    'inline_markup': 'This change adds formatting other than bold, italic, links and line breaks.',
    'insert_anchor': 'A new paragraph or list item can only follow an existing one. Cancel the change and add it after one.',
    'invalid_id': 'An element in this change has an id the deck doesn’t allow.',
    'last_list_item': 'A list needs at least one item. Edit the item instead of deleting it.',
    'link_href': 'A link must use http, https or mailto.',
    'missing_id': 'An element in this change has no id.',
    'missing_target': 'The element you changed is no longer in the deck. Cancel the change and try again.',
    'nested_anchor': 'This change puts a link inside another link. Cancel the change and try again.',
    'notes_count': 'A slide can have only one notes block.',
    'notes_marker': 'This change adds a notes block the deck doesn’t recognize.',
    'notes_visibility': 'Notes must stay hidden on the slide.',
    'op_count': 'This change is too large to save at once. Save in smaller steps.',
    'op_shape': 'This change couldn’t be read. Cancel the change and try again.',
    'root_tokens': 'The deck’s font tokens are missing. Cancel the change and try again.',
    'sibling_target': 'Only list items and paragraphs can be added or deleted.',
    'slide_aspect_ratio': 'The slide size setting is missing. Cancel the change and try again.',
    'slide_layout': 'This change gives a slide a layout the deck doesn’t have.',
    'slide_sequence': 'The slides are out of order. Cancel the change and try again.',
    'slide_structure': 'This change breaks a slide’s structure. Cancel the change and try again.',
    'source_repaired': 'The browser repaired this change’s markup, so it can’t be saved as written. Cancel the change and try again.',
    'structural_id': 'This change gives an id to a container element.',
    'style_count': 'The deck must have exactly one style block.',
    'style_on_non_text': 'Font settings are allowed only on text elements.',
    'stylesheet_template': 'This change alters the deck’s styles, which must match its template. Cancel the change and try again.',
    'text_target': 'Text and font changes apply only to text elements.',
    'undeclared_token': 'This change uses a font setting the deck doesn’t define.',
    'unsafe_css': 'This change adds a style the deck doesn’t allow.',
    'utf8': 'This change contains characters the deck can’t store.',
}


def deck_refusal_message(rule: str) -> str:
    return REFUSAL_MESSAGES.get(rule, "This change can’t be saved. Cancel it and try again.")


class DeckHTMLValidationError(ValueError):
    """A contract refusal without candidate content in its diagnostic."""

    def __init__(self, rule: str, element_id: str | None = None, op_kind: str | None = None):
        self.rule = rule
        self.element_id = element_id if isinstance(element_id, str) and ID_PATTERN.fullmatch(element_id) else None
        self.op_kind = op_kind
        # IDs and input HTML are deliberately excluded from the log-safe message.
        super().__init__(f'deck_html: {rule}')


def _fail(rule: str, element_id: str | None = None) -> NoReturn:
    raise DeckHTMLValidationError(rule, element_id)


def _children(node):
    return [child for child in node if isinstance(child.tag, str)]


def _serialize(root) -> bytes:
    # Serialize the element, not ElementTree: replace any source DTD and exclude
    # document siblings. Never pretty-print: text and sibling tails are evidence.
    for node in root.iter():
        if node.tag in TEXT_TAGS and node.text is None and len(node) == 0:
            # libxml omits </li> for a childless node with text=None. An empty
            # text node retains the close tag without changing flattened text.
            node.text = ''
    return html.tostring(root, encoding='utf-8', method='html', pretty_print=False,
                         with_tail=False, doctype='<!DOCTYPE html>')
