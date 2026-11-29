"""Plan a one-dimension rerun from pinned saved answers (L523, L673).

plan_rerun reads the source run config, its pinned facts and the saved packets, and builds
every selected request first. K1: the bytes in the packet slot of each built message
must equal the saved packet.md bytes that the source config pins. One mismatch refuses
the plan before any call or write. The other three dimensions keep the source answers;
plan_rerun pins their files for engine_rerun_run to copy. Errors are fixed codes; refusal
rows hold session ids, counts and sha256 values only.
"""

import json
from dataclasses import dataclass, field, replace
from pathlib import Path

from aiw_scoring.candidates import BUILDERS, render_block
from aiw_scoring.engine_request import build_messages, request_body
from aiw_scoring.engine_saved import inventory
from aiw_scoring.evidence_derivation import validate_derivation_facts
from aiw_scoring.hashes import digest
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rating_packet import parse_packet
from aiw_scoring.rubric import DIMENSIONS, load_rubric, read_json
from aiw_scoring.rubric_schemas import wire_schema
from aiw_scoring.saved_inputs import identifier, pinned_json, run_facts, safe_path
from aiw_scoring.score_versions_chunks import is_session_id
from aiw_scoring.step_prompts_v6 import study1_facts
from aiw_scoring.step_scorer_io import answer_path

DIMENSION = "description"
FORMAT = "engine_rerun_v1"
STEPS_VERSION = 6
PACKET = b"{{PACKET}}"
# Per-session inventories of the legacy config that the new run keeps for its sessions.
INVENTORIES = ("tasks", "ai_failure_context", "packet_ids", "active_library_items")
REQUIRED = ("model", "backend", "reasoning_effort", "repeats", "ai_failure_rule", "final_count")
SHOWN = 50


class RerunRefusal(ValueError):
    """A fixed code; ``ids`` holds only session ids, counts and sha256 values."""

    def __init__(self, code, **ids):
        super().__init__(code)
        self.ids = ids


@dataclass(frozen=True)
class Plan:
    """Every input of the re-run, checked before any call.

    ``config`` is the new run receipt without the mode keys (dry_run, code,
    base_url_sha256) that engine_rerun_run adds. ``copies`` maps each copied file, relative
    to a run folder, to its sha256. ``k1`` holds the K1 counts and sha256 values.
    """

    spec: object
    root: Path
    source_run: str
    config: dict
    facts: dict
    schemas: dict
    messages: dict
    copies: dict
    k1: dict
    dimension: str = DIMENSION
    tables: dict = field(default_factory=dict)
    wires: dict = field(default_factory=dict)
    copy_paths: dict = field(default_factory=dict)


def entries(values):
    """Refusal details for requested entries: a count and a sha256, never the values."""
    return dict(count=len(values), sha256=digest(json.dumps([str(v) for v in values]).encode()))


def select_sessions(source_sessions, wanted=None):
    """The source run's sessions in source order; ``wanted`` (a list) narrows them."""
    if wanted is None:
        return list(source_sessions)
    invalid = [value for value in wanted if not is_session_id(value)]
    if invalid:
        raise RerunRefusal("engine_rerun_sessions_invalid", **entries(invalid))
    if not wanted or len(set(wanted)) != len(wanted):
        raise RerunRefusal("engine_rerun_sessions_invalid")
    unknown = [sid for sid in wanted if sid not in set(source_sessions)]
    if unknown:
        raise RerunRefusal("engine_rerun_session_not_in_source", **entries(unknown))
    keep = set(wanted)
    return [sid for sid in source_sessions if sid in keep]


def packet_slot(package, facts, content, dimension=DIMENSION, candidates=None):
    """The bytes in the {{PACKET}} slot of a built message, or None when the frame differs."""
    template = package.templates.get(dimension, package.template)
    head, tail = template.split(PACKET)
    # The facts sheet bytes of engine_request.build_messages, repeated on purpose: the
    # builder does not return them.
    sheet = (json.dumps(facts, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    start, end = (
        replace(package, template=part,
                templates={dimension: part} if dimension in package.templates else {}).render(
                    dimension, facts_sheet=sheet, packet=b"", candidates=candidates)
        for part in (head, tail)
    )
    if len(content) < len(start) + len(end) or not (
        content.startswith(start) and content.endswith(end)
    ):
        return None
    return content[len(start) : len(content) - len(end)]


def check_source(spec, source, dimension=DIMENSION):
    """Check validation revision, one repeat, route and the new use's official rubric."""
    if source.get("scorer") != (spec.base or spec).specification["revision"] or (
        source.get("steps_version") != STEPS_VERSION
    ):
        raise RerunRefusal("engine_rerun_source_version")
    if any(key not in source for key in REQUIRED):
        raise RerunRefusal("engine_rerun_source_field_missing")
    if source["backend"] != "litellm":
        raise RerunRefusal("engine_rerun_source_backend")
    if source["repeats"] != 1:
        raise RerunRefusal("engine_rerun_source_repeats")
    inventory(source)
    if dimension == "discernment":
        from aiw_scoring.version_pins import version_pins

        recorded = source.get("rubric", {})
        if (recorded.get("revision") != "draft_13"
                or recorded.get("sha256") != version_pins()["rubric_sha256"]):
            raise RerunRefusal("engine_rerun_source_rubric")
        if source["reasoning_effort"] != "high":
            raise RerunRefusal("engine_rerun_source_effort")


def source_copies(source_dir, sessions, dimension=DIMENSION):
    """sha256 of every source answer and derived file of the three kept dimensions."""
    copies = {}
    for sid in sessions:
        for dim in DIMENSIONS:
            if dim == dimension:
                continue
            for path in (
                answer_path(Path("."), sid, dim, 1),
                Path("derived") / sid / f"{dim}.r1.json",
            ):
                try:
                    copies[path.as_posix()] = digest(safe_path(source_dir / path).read_bytes())
                except OSError:
                    raise RerunRefusal("engine_rerun_source_cell_missing", session=sid) from None
    return copies


def build_requests(spec, packets, source, sessions, facts, dimension=DIMENSION):
    """Messages and body hashes for every session, then K1 over all of them."""
    packages = {task: generate_prompts(spec, value) for task, value in facts.items()}
    messages, requests, rows, tables, kept = {}, {}, [], {}, {}
    for sid in sessions:
        task, pins = source["tasks"][sid], source["sha256"]["packets"][sid]
        folder = packets / identifier(sid)
        try:
            name = "facts-sheet.json"
            packet_facts = pinned_json(folder / name, pins[name])
            name = "packet.md"
            raw = safe_path(folder / name).read_bytes()
        except OSError:
            # A missing packet folder or file is a K1 mismatch, not a code error.
            rows.append(dict(session=sid, file=name, expected=pins[name], request=None))
            continue
        if study1_facts(packet_facts) != facts[task]:
            raise RerunRefusal("engine_rerun_packet_facts_mismatch", session=sid)
        text = raw.decode("utf-8")
        package = packages[task]
        block = None
        if dimension in package.wires:
            tables[sid] = BUILDERS[package.builder](parse_packet(text)["trace"])
            block = render_block(tables[sid])
        messages[sid] = build_messages(spec, dimension, facts[task], text)
        content = messages[sid][0]["content"].encode("utf-8")
        slot = packet_slot(package, facts[task], content, dimension, block)
        found = None if slot is None else digest(slot)
        if found != pins["packet.md"]:
            rows.append(
                dict(session=sid, file="packet.md", expected=pins["packet.md"], request=found)
            )
        # The nonce is random per call; the receipt hashes the body with an empty nonce.
        body = request_body(
            dimension,
            messages[sid],
            wire_schema(package.wires.get(dimension, package.schemas[dimension])),
            model=source["model"],
            reasoning_effort=source["reasoning_effort"],
            nonce="",
        )
        requests[sid] = digest(json.dumps(body).encode("utf-8"))
        if dimension == "discernment" and found == pins["packet.md"]:
            from aiw_scoring.engine_rerun_checks import kept_requests

            kept[sid] = kept_requests(spec, source, sid, text, facts[task])
    k1 = dict(
        checked=len(sessions),
        equal=len(sessions) - len(rows),
        mismatch_count=len(rows),
        packets_sha256=digest(
            "".join(
                f"{s} {source['sha256']['packets'][s]['packet.md']}\n" for s in sessions
            ).encode()
        ),
        requests_sha256=digest("".join(f"{s} {requests.get(s)}\n" for s in sessions).encode()),
    )
    if rows:
        raise RerunRefusal("engine_rerun_k1_packet_mismatch", k1=k1, mismatches=rows[:SHOWN])
    return messages, requests, packages, k1, tables, kept


def plan_rerun(runs_root, source_run, rubric, *, sessions=None, packets=None,
               dimension=DIMENSION) -> Plan:
    """Check the source run and the rubric, then build and K1-check every request.

    ``sessions`` (a list of ids) narrows the source run's sessions. ``packets`` is the
    saved packets folder (default <runs_root>/packets, the legacy build layout); the source
    config pins every packet file. Nothing is written.
    """
    if dimension not in DIMENSIONS:
        raise RerunRefusal("engine_rerun_dimension")
    if dimension == "discernment":
        from aiw_scoring.score_versions_pins import package_draft15

        bound = package_draft15().rubric
        spec = load_rubric(rubric)
        if spec.sha256 != bound.sha256:
            raise RerunRefusal("engine_rerun_rubric_not_draft15")
        spec = bound
    else:
        spec = load_rubric(rubric)
    if spec.specification.get("derivation", {}).get("description_contract") is None:
        raise RerunRefusal("engine_rerun_rubric_without_item_21")
    root = Path(runs_root)
    source_dir = root / identifier(source_run)
    raw = safe_path(source_dir / "config.json").read_bytes()
    source = read_json(raw)
    check_source(spec, source, dimension)
    selected = select_sessions(source["sessions"], sessions)
    for sid in selected:
        if source["ai_failure_context"][sid]["packet_ids"] != source["packet_ids"][sid]:
            raise RerunRefusal("engine_rerun_context_mismatch", session=sid)
    facts = run_facts(root, dict(facts_sha256=source["sha256"]))
    for value in facts.values():
        validate_derivation_facts(spec, value)
    copies = source_copies(source_dir, selected, dimension)
    messages, requests, packages, k1, tables, kept = build_requests(
        spec, root / "packets" if packets is None else Path(packets),
        source, selected, facts, dimension
    )
    schemas = {task: package.schemas[dimension] for task, package in packages.items()}
    pins = source["sha256"]
    config = dict(
        version=1,
        format=FORMAT,
        scorer=source["scorer"],
        steps_version=STEPS_VERSION,
        dimensions=list(source["dimensions"]),
        rerun_dimensions=[dimension],
        **{key: source[key] for key in REQUIRED},
        sessions=selected,
        **{
            key: {sid: source[key][sid] for sid in selected} for key in INVENTORIES if key in source
        },
        sha256=dict(
            index=pins["index"],
            facts=pins["facts"],
            effective_facts=pins["effective_facts"],
            packets={sid: pins["packets"][sid] for sid in selected},
            **{f"{dimension}_requests": requests},
        ),
        rubric=dict(
            revision=spec.specification["revision"],
            sha256=spec.sha256,
            template_sha256={str(t): digest(p.templates.get(dimension, p.template))
                             for t, p in packages.items()},
            **{f"{dimension}_prompt_sha256": {
                str(t): digest(p.instructions[dimension]) for t, p in packages.items()
            },
            f"{dimension}_schema_sha256": {
                str(t): digest(json.dumps(wire_schema(
                    packages[t].wires.get(dimension, s))).encode())
                for t, s in schemas.items()
            }},
        ),
        source=dict(
            run=source_run,
            config_sha256=digest(raw),
            sessions=len(source["sessions"]),
            copied_files=len(copies),
            copied_sha256=digest("".join(f"{p} {s}\n" for p, s in sorted(copies.items())).encode()),
        ),
        session_selection=None
        if sessions is None
        else dict(sessions=len(selected), sha256=digest("\n".join(selected).encode())),
    )
    if dimension == "discernment":
        config.update(kept_revision="draft_13", kept_requests=kept, inputs_root=str(root.resolve()),
                      packets_root=str((root / "packets" if packets is None
                                        else Path(packets)).resolve()),
                      source_runs=[dict(root=str(root.resolve()), run=source_run,
                                        config_sha256=digest(raw), sessions=selected)])
    return Plan(spec, root, source_run, config, facts, schemas, messages, copies, k1,
                dimension=dimension, tables=tables,
                wires={task: p.wires[dimension] for task, p in packages.items()
                       if dimension in p.wires},
                copy_paths={path: source_dir / path for path in copies})
