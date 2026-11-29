"""Draft 13 source-owned cuts, ported from the 48-check cut_and_rejoin probe.

The cutter derives source ownership from each authenticated generation plan.
"""

import re
from typing import Any

from aiw_scoring.rubric_generation import generation_plan

MNS = "dil_unshared_removals"
HEADING = re.compile(rb"^(#{2,3}) (.*)$")
FIELDS_AT_END = re.compile(rb"\(([a-z_]+(?:, [a-z_]+)*)\)\s*$")
SUB_BLOCK = re.compile(rb"^Item \d+\. .*?\(([a-z_]+)[;)]")
FRAGMENT = re.compile(rb"([a-z_]+) \((?:items? [^)]*|record only)\)")


def owned_spans(raw, judge):
    """[(start, end, owners)] for the spans one or more judge sources own, plus Output slots."""
    lines, offsets, offset = raw.splitlines(keepends=True), [], 0
    for line in lines:
        offsets.append(offset)
        offset += len(line)
    offsets.append(offset)
    spans: list[Any] = []
    output: tuple[int, int] | None = None
    heads = [i for i, line in enumerate(lines) if HEADING.match(line.rstrip(b"\n"))]
    for n, i in enumerate(heads):
        end_line = heads[n + 1] if n + 1 < len(heads) else len(lines)
        text = lines[i].rstrip(b"\n")
        heading = HEADING.match(text)
        assert heading is not None  # heads contains only matching line indices.
        level, title = heading.groups()
        if title.startswith(b"Output"):
            output = (i, end_line)
            continue
        if level != b"###":
            continue
        match = FIELDS_AT_END.search(title)
        owners = tuple(f.decode() for f in match.group(1).split(b", ")) if match else ()
        owners = tuple(f for f in owners if f in judge)
        sub_matches = {j: m for j in range(i + 1, end_line) if (m := SUB_BLOCK.match(lines[j]))}
        subs = list(sub_matches)
        if owners:
            spans.append((offsets[i], offsets[end_line], owners, "section"))
        elif subs:
            group = tuple(sub_matches[j].group(1).decode() for j in subs)
            spans.append((offsets[i], offsets[subs[0]], group, "group_head"))
            for k, j in enumerate(subs):
                stop = subs[k + 1] if k + 1 < len(subs) else end_line
                owner = sub_matches[j].group(1).decode()
                spans.append((offsets[j], offsets[stop], (owner,), "sub_block"))
    if output:
        for j in range(*output):
            line = lines[j]
            if not line.startswith(b"- "):
                continue
            head = line.partition(b": ")[0]
            frags = FRAGMENT.findall(head)
            names = [f.decode() for f in frags if f.decode() in judge]
            if not names or names[0] in ("cannot_assess_items",):
                continue
            if len(names) > 1 and head.count(b", ") == len(names) - 1 and b". " not in head:
                spans.append((offsets[j], offsets[j + 1], tuple(names), "slot"))
            else:
                spans.append((offsets[j], offsets[j + 1], tuple(names), "line"))
    return spans


def refine(spec, judge):
    """The draft 13 plan with each range split at owned spans; returns {dim: [piece]}."""
    plan = generation_plan(spec)
    spans = {key: owned_spans(raw, judge) for key, raw in spec.prose.items()}
    result = {}
    fixed = spec.specification.get("derivation", {}).get("candidates_contract", {}).get("dimension")
    for dimension in plan["dimensions"]:
        if dimension["dimension"] == fixed:
            result[fixed] = [dict(section=section, owners=(), kind="frame")
                             for section in dimension["sections"]]
            continue
        pieces = []
        for section in dimension["sections"]:
            if "block" in section:
                pieces.append(dict(section=section, owners=(MNS,), kind="block"))
                continue
            start, end = section["range"]
            cuts = sorted({start, end} | {p for s, e, _, _ in spans[section["prose"]]
                                          for p in (s, e) if start < p < end})
            for a, b in zip(cuts, cuts[1:], strict=False):
                hit = [(o, k) for s, e, o, k in spans[section["prose"]] if s <= a and b <= e]
                owners, kind = hit[0] if hit else ((), "frame")
                piece = dict(section=dict(section, range=[a, b]), owners=owners, kind=kind)
                if section["when"] != "always":
                    piece["owners"] = (MNS,) if section["when"] == "must_not_share" else ()
                    piece["not_owner"] = MNS if section["when"] == "no_must_not_share" else None
                    piece["kind"] = "mns_variant"
                pieces.append(piece)
        result[dimension["dimension"]] = pieces
    return result


def slot_text(raw, selected):
    head, sep, tail = raw.partition(b": ")
    body = head[2:]
    frags = body.split(b", ")
    kept = []
    for fragment in frags:
        match = FRAGMENT.match(fragment)
        assert match is not None  # The cutter tags a slot only for field fragments.
        if match.group(1).decode() in selected:
            kept.append(fragment)
    return b"- " + b", ".join(kept) + sep + tail if kept else b""
