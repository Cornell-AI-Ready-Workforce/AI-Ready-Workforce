"""Rule tables and the refusal type for the source_html_v1 contract.

Contract: architecture/source-html-v1.md. Rules not named by the contract
(`source_document`, `source_file_size`) and the extensions marked below are
the strictest reading of an open point. `source_webrtc` is owner decision H21.
"""
from __future__ import annotations

import re

from typing import NoReturn

MAX_BYTES = 2_097_152  # H14 guard, measured in UTF-8 bytes.
STAMP_KEY = 'source_checked_sha256'
DATA_BLOCK_ATTRIBUTE = 'data-source-data'
DATA_BLOCK_TYPE = 'application/json'
SOURCE_EMAIL_FIELDS = ('from', 'to', 'cc', 'bcc', 'date', 'subject')

# Matched on the local name in any namespace. The contract list and noscript,
# plus four tags that embed another document (frameset, fencedframe, portal, applet).
FORBIDDEN_TAGS = frozenset({
    'link', 'iframe', 'frame', 'object', 'embed', 'audio', 'video', 'source',
    'track', 'base', 'form', 'noscript',
    'frameset', 'fencedframe', 'portal', 'applet',
})
# A `template` with one of these attributes becomes a declarative shadow root that
# a browser renders; the text projection skips template contents, so it is refused.
SHADOW_ROOT_ATTRIBUTES = frozenset({'shadowrootmode', 'shadowroot'})
# H21: CSP does not govern WebRTC, so a frame could open a peer connection.
# Defence in depth for a trusted-author channel: a plain case-sensitive text
# scan of script text, on* attributes and javascript: URLs, string literals
# included. It does not catch obfuscated names; pack review and the trust in
# pack authors cover those.
WEBRTC_NAMES = re.compile(r'webkitRTCPeerConnection|mozRTCPeerConnection|RTCPeerConnection|RTCDataChannel')
# Attributes that load a resource whatever their value.
LOADING_ATTRIBUTES = frozenset({'srcset', 'ping'})
# SVG paint attributes are refused whatever their value; colours go in CSS (H10).
SVG_PAINT_ATTRIBUTES = frozenset({'fill', 'stroke', 'stop-color', 'flood-color', 'lighting-color', 'color'})
MATHML_COLOUR_ATTRIBUTES = frozenset({'mathcolor', 'mathbackground'})  # refused like SVG paint
SVG_ANIMATION_TAGS = frozenset({'animate', 'animateMotion', 'animateTransform', 'set'})  # `fill` is timing here
# Attributes whose value an SVG animation applies; a url() in them may load a resource.
SVG_ANIMATION_VALUES = frozenset({'to', 'from', 'by', 'values'})
# SVG elements that change the document over time: like scripts, only the headless check sees their effect.
SVG_ANIMATION_ELEMENTS = SVG_ANIMATION_TAGS | {'discard'}
# Other CSS-valued SVG presentation attributes: checked like a declaration.
# `text-decoration` is the shorthand, so its value can carry a colour (SVG 2 § Presentation attributes).
SVG_CSS_ATTRIBUTES = frozenset({
    'filter', 'clip-path', 'mask', 'marker-start', 'marker-mid', 'marker-end', 'cursor', 'text-decoration',
})
# Legacy HTML colour attributes, by element, in addition to `bgcolor` on any
# element. Legacy colour parsing turns any value into a literal colour.
HTML_COLOUR_ATTRIBUTES = {
    'body': frozenset({'text', 'link', 'vlink', 'alink'}),
    'font': frozenset({'color'}), 'basefont': frozenset({'color'}), 'hr': frozenset({'color'}),
    'table': frozenset({'bordercolor'}),
}
IMAGE_DATA_URL = re.compile(r'data:image/(?:png|jpeg|gif|webp)[;,]', re.I)
FONT_DATA_URL = re.compile(r'data:font/(?:woff|woff2)[;,]', re.I)

TEXT_EXCLUDED_TAGS = frozenset({'script', 'style', 'template', 'noscript'})  # noscript is also refused
# HTML elements whose default display is not inline. Table cells count as
# blocks so adjacent cells never join into one word.
BLOCK_TAGS = frozenset({
    'address', 'article', 'aside', 'blockquote', 'body', 'caption', 'center',
    'dd', 'details', 'dialog', 'dir', 'div', 'dl', 'dt', 'fieldset',
    'figcaption', 'figure', 'footer', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'header', 'hgroup', 'hr', 'legend', 'li', 'listing', 'main', 'menu', 'nav',
    'ol', 'optgroup', 'option', 'p', 'plaintext', 'pre', 'search', 'section',
    'summary', 'table', 'tbody', 'td', 'tfoot', 'th', 'thead', 'tr', 'ul', 'xmp',
})
SVG_BLOCK_TAGS = frozenset({'text', 'title', 'desc'})  # positioned independently

# CSS Color 4 named colours, system colours and deprecated system colours.
# Identifiers count as colours only in colour-valued positions (below).
NAMED_COLOURS = frozenset("""
aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond
blue blueviolet brown burlywood cadetblue chartreuse chocolate coral
cornflowerblue cornsilk crimson cyan darkblue darkcyan darkgoldenrod darkgray
darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid
darkred darksalmon darkseagreen darkslateblue darkslategray darkslategrey
darkturquoise darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue
firebrick floralwhite forestgreen fuchsia gainsboro ghostwhite gold goldenrod
gray green greenyellow grey honeydew hotpink indianred indigo ivory khaki
lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan
lightgoldenrodyellow lightgray lightgreen lightgrey lightpink lightsalmon
lightseagreen lightskyblue lightslategray lightslategrey lightsteelblue
lightyellow lime limegreen linen magenta maroon mediumaquamarine mediumblue
mediumorchid mediumpurple mediumseagreen mediumslateblue mediumspringgreen
mediumturquoise mediumvioletred midnightblue mintcream mistyrose moccasin
navajowhite navy oldlace olive olivedrab orange orangered orchid palegoldenrod
palegreen paleturquoise palevioletred papayawhip peachpuff peru pink plum
powderblue purple rebeccapurple red rosybrown royalblue saddlebrown salmon
sandybrown seagreen seashell sienna silver skyblue slateblue slategray
slategrey snow springgreen steelblue tan teal thistle tomato turquoise violet
wheat white whitesmoke yellow yellowgreen
accentcolor accentcolortext activetext buttonborder buttonface buttontext
canvas canvastext field fieldtext graytext highlight highlighttext linktext
mark marktext selecteditem selecteditemtext visitedtext
activeborder activecaption appworkspace background buttonhighlight buttonshadow
captiontext inactiveborder inactivecaption inactivecaptiontext infobackground
infotext menu menutext scrollbar threeddarkshadow threedface threedhighlight
threedlightshadow threedshadow window windowframe windowtext
""".split())
COLOUR_FUNCTIONS = frozenset({
    'rgb', 'rgba', 'hsl', 'hsla', 'hwb', 'lab', 'lch', 'oklab', 'oklch', 'color',
    'device-cmyk',
})
# Colour-valued properties, after removing a vendor prefix: these names, any
# name ending in `-color`, and these prefixes (shorthands and longhands).
# Custom properties are colour-valued where a colour position reads them.
COLOUR_PROPERTIES = frozenset({
    'color', 'fill', 'stroke', 'box-shadow', 'text-shadow', 'text-stroke',
    'override-colors',  # descriptor in @font-palette-values
})
COLOUR_PROPERTY_PREFIXES = ('background', 'border', 'outline', 'text-decoration', 'text-emphasis', 'column-rule')
# Functions whose arguments are colour-valued in any property (gradients match by suffix).
COLOUR_ARGUMENT_FUNCTIONS = frozenset({'drop-shadow', 'color-mix', 'light-dark', 'contrast-color'})
HEX_COLOUR = re.compile(r'(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})\Z', re.I)
# The app theme tokens (H10); a source may read them but not redefine them.
THEME_TOKEN_PREFIXES = ('--doc-', '--chart-')
# Functions whose string arguments are URLs.
URL_STRING_FUNCTIONS = frozenset({'url', 'src', 'image', 'image-set', '-webkit-image-set', 'cross-fade'})


class SourceHTMLValidationError(ValueError):
    """A pack-build refusal. `detail` names the element, attribute or CSS
    property that failed, never content, so it is safe to log."""

    def __init__(self, rule: str, detail: str | None = None):
        self.rule = rule
        self.detail = detail
        super().__init__(f'source_html: {rule}' + (f' ({detail})' if detail else ''))


def _fail(rule: str, detail: str | None = None) -> NoReturn:
    raise SourceHTMLValidationError(rule, detail)
