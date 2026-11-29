"""Parse the ``playwright-cli`` accessibility snapshot into a model-readable view.

The snapshot file is a 2-space-indented accessibility tree, one node per line::

    - generic [active] [ref=e1]:
      - heading "Hi" [level=1] [ref=e2]
      - button "Go" [ref=e3]
      - textbox "name" [ref=e4]
      - paragraph [ref=e7]: Confirm consent, assessment rules, and setup.

Each node is ``<role> ["name"] [state]... [ref=eN]`` with an optional trailing
``: text`` value. ``parse_snapshot`` turns that into:

* ``screen``   -- a cleaned, ref-annotated outline the decider reads, and
* ``controls`` -- the interactive subset (buttons/links/inputs/tabs/...) the
  decider is told to act on, each carrying its ``@ref`` and label.

This module is pure (no IO) so it is unit-testable against fixed snapshots.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Roles a blinded agent can actually act on. Anything else is reading material.
INTERACTIVE_ROLES: frozenset[str] = frozenset(
    {
        "button",
        "link",
        "textbox",
        "searchbox",
        "combobox",
        "checkbox",
        "radio",
        "switch",
        "tab",
        "menuitem",
        "menuitemcheckbox",
        "menuitemradio",
        "option",
        "slider",
        "spinbutton",
        "textarea",
        "treeitem",
    }
)

# Boolean state flags we surface to the decider so it never acts on a dead control.
_NOTABLE_STATES: tuple[str, ...] = (
    "disabled",
    "active",
    "checked",
    "selected",
    "expanded",
    "pressed",
    "readonly",
    "required",
    "focused",
)

# Keep prompts bounded, but generous enough that a data-analysis agent can actually
# read the platform's own data tables (the Materials tab stacks several 20-row
# previews). Too small a cap hides the data the candidate is supposed to analyze.
_MAX_TEXT_CHARS = 320
_MAX_SCREEN_CHARS = 48000

_LINE_RE = re.compile(
    r"^(?P<indent>[ ]*)-[ ]+"
    r"(?P<role>[A-Za-z][\w-]*)"
    r'(?:[ ]+"(?P<name>(?:[^"\\]|\\.)*)")?'
    r"(?P<attrs>(?:[ ]*\[[^\]]*\])*)"
    r"(?:[ ]*:[ ]?(?P<text>.*))?$"
)
_ATTR_RE = re.compile(r"\[([^\]]*)\]")


@dataclass(frozen=True)
class Node:
    """One line of the accessibility tree."""

    depth: int
    role: str
    name: str
    ref: str | None
    text: str
    states: dict[str, str | bool]

    @property
    def label(self) -> str:
        return self.name or self.text or self.role


@dataclass(frozen=True)
class Control:
    """An interactive element the decider may target."""

    ref: str
    role: str
    name: str
    states: dict[str, str | bool] = field(default_factory=dict)

    @property
    def disabled(self) -> bool:
        return bool(self.states.get("disabled"))

    def render(self) -> str:
        flags = [s for s in _NOTABLE_STATES if self.states.get(s)]
        suffix = f" ({', '.join(flags)})" if flags else ""
        name = f' "{self.name}"' if self.name else ""
        return f"[@{self.ref}] {self.role}{name}{suffix}"


@dataclass(frozen=True)
class Snapshot:
    """A parsed page: readable ``screen`` text plus actionable ``controls``."""

    nodes: tuple[Node, ...]
    controls: tuple[Control, ...]
    screen: str
    page_url: str | None = None
    page_title: str | None = None
    truncated: bool = False

    @property
    def refs(self) -> frozenset[str]:
        return frozenset(n.ref for n in self.nodes if n.ref)

    @property
    def visible_text(self) -> str:
        """Human-facing node names and text, without accessibility-tree syntax."""
        fragments = (
            " ".join(fragment.split())
            for node in self.nodes
            for fragment in (node.name, node.text)
            if fragment.strip()
        )
        return " ".join(fragments)

    def control_for(self, ref: str) -> Control | None:
        ref = ref.lstrip("@")
        for control in self.controls:
            if control.ref == ref:
                return control
        return None

    def render_controls(self, *, include_disabled: bool = True) -> str:
        rows = [
            c.render()
            for c in self.controls
            if include_disabled or not c.disabled
        ]
        return "\n".join(rows) if rows else "(no interactive controls detected)"


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _parse_attrs(raw: str) -> tuple[str | None, dict[str, str | bool]]:
    ref: str | None = None
    states: dict[str, str | bool] = {}
    for token in _ATTR_RE.findall(raw):
        token = token.strip()
        if not token:
            continue
        if token.startswith("ref="):
            ref = token[4:].strip() or None
        elif token.startswith("box="):
            continue  # geometry; irrelevant to a text decider
        elif "=" in token:
            key, _, value = token.partition("=")
            states[key.strip()] = value.strip()
        else:
            states[token] = True
    return ref, states


def _parse_line(line: str) -> Node | None:
    match = _LINE_RE.match(line)
    if not match:
        return None
    indent = match.group("indent") or ""
    role = match.group("role")
    name = match.group("name") or ""
    ref, states = _parse_attrs(match.group("attrs") or "")
    text = _clip(match.group("text") or "", _MAX_TEXT_CHARS)
    # Unescape the two characters Playwright escapes inside quoted names.
    name = name.replace('\\"', '"').replace("\\\\", "\\")
    return Node(
        depth=len(indent) // 2,
        role=role,
        name=name,
        ref=ref,
        text=text,
        states=states,
    )


def _render_node(node: Node) -> str:
    indent = "  " * node.depth
    name = f' "{node.name}"' if node.name else ""
    flags = [s for s in _NOTABLE_STATES if node.states.get(s)]
    flag_str = f" [{', '.join(flags)}]" if flags else ""
    ref = f" @{node.ref}" if node.ref else ""
    value = f": {node.text}" if node.text else ""
    return f"{indent}- {node.role}{name}{flag_str}{ref}{value}"


def parse_snapshot(text: str) -> Snapshot:
    """Parse a raw snapshot ``.yml`` body into a :class:`Snapshot`."""

    page_url: str | None = None
    page_title: str | None = None
    nodes: list[Node] = []
    rendered: list[str] = []

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue
        stripped = line.strip()
        # Tolerate a ``Page URL:`` / ``Page Title:`` / fenced preamble if present.
        if stripped.startswith("Page URL:"):
            page_url = stripped[len("Page URL:") :].strip()
            continue
        if stripped.startswith("Page Title:"):
            page_title = stripped[len("Page Title:") :].strip()
            continue
        if stripped.startswith("```") or stripped.startswith("# "):
            continue
        node = _parse_line(line)
        if node is None:
            # Keep unrecognized but non-empty lines as raw reading material.
            rendered.append(line)
            continue
        nodes.append(node)
        rendered.append(_render_node(node))

    controls = tuple(
        Control(ref=n.ref, role=n.role, name=n.name or n.text, states=n.states)
        for n in nodes
        if n.ref and n.role in INTERACTIVE_ROLES
    )

    screen_full = "\n".join(rendered)
    truncated = len(screen_full) > _MAX_SCREEN_CHARS
    if truncated:
        screen_full = (
            screen_full[:_MAX_SCREEN_CHARS].rstrip()
            + "\n… [screen truncated — scroll for more]"
        )

    return Snapshot(
        nodes=tuple(nodes),
        controls=controls,
        screen=screen_full,
        page_url=page_url,
        page_title=page_title,
        truncated=truncated,
    )
