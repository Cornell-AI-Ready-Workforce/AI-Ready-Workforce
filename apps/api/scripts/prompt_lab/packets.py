"""Select one session and its prior attempt from an export into private per-session folders."""

from contextlib import contextmanager
import csv
import json
from pathlib import Path
import tempfile
from zipfile import ZipFile, BadZipFile
from uuid import UUID

from .cases import resolve_input
from .errors import LabError
from .storage import private_dir, write_text


def pack_path(case, ctx):
    if ctx.arm == "production":
        return None
    value = case.pack or ctx.runtime.get("pack")
    if value is None:
        return None
    path = Path(value).expanduser()
    if not path.is_absolute() and not (ctx.tree / path).resolve().is_relative_to(ctx.tree.resolve()):
        raise LabError("pack_absolute_path_required", status="unavailable")
    path = (ctx.tree / path).resolve()
    if not path.is_dir():
        raise LabError("pack_missing", status="unavailable")
    return path


def _selector(source, case):
    index = (source if source.is_dir() else source.parent) / "blind" / "index.csv"
    if index.is_file():
        with index.open() as handle:
            rows = [row for row in csv.DictReader(handle) if row["pid"] == case.input["pid"]]
        if len(rows) == 1:
            return rows[0].get(f"t{case.input['task']}_session")
    return None


def _select_session(sessions, participants, case, selected_id):
    pid, task = case.input["pid"], case.input["task"]
    identities = {pid}
    session_ids = {row["session_id"] for row in participants if row.get("id") == pid and row.get("session_id")}
    for row in participants:
        if pid in (row.get("id"), row.get("pid"), row.get("participant_label"), row.get("candidate_id")):
            identities.update(str(row[key]) for key in ("id", "candidate_id") if row.get(key))
    selected = []
    for row in sessions:
        attempt = row.get("instrument_snapshot", {}).get("attempt", {})
        if attempt.get("index") != task:
            continue
        if (
            row["id"] == selected_id
            if selected_id
            else row.get("candidate_id") in identities
            or row.get("policy", {}).get("participant_label") == pid
            or row.get("policy", {}).get("assessment_participant_id") == pid
            or row["id"] in session_ids
        ):
            selected.append(row)
    if len(selected) != 1:
        raise LabError("export_session_missing_or_ambiguous", status="unavailable")
    prior = selected[0].get("policy", {}).get("source_session_id")
    if prior and sum(row["id"] == prior for row in sessions) > 1:
        raise LabError("prior_attempt_ambiguous", status="unavailable")
    return selected[0]


@contextmanager
def packet_scope(case, ctx):
    from scripts.rescore_export import one_row

    source = resolve_input(case)
    private_dir(ctx.frozen_dir)
    with tempfile.TemporaryDirectory(prefix="packet-", dir=ctx.frozen_dir) as temporary:
        try:
            root = Path(temporary)
            if source.is_file():
                with ZipFile(source) as archive:
                    manifest = json.loads(archive.read("manifest.json"))
                    if manifest.get("export_kind") != "raw" or manifest.get("layout") != "per_run_record_class_jsonl":
                        raise LabError("raw_export_required", status="unavailable")
                    records = {
                        Path(name).stem: [json.loads(line) for line in archive.read(name).splitlines() if line]
                        for name in archive.namelist()
                        if Path(name).parent == Path("records") and name.endswith(".jsonl")
                    }
                    records.setdefault("reports", [])
                selected = _select_session(
                    records["sessions"], records.get("participants", []), case, _selector(source, case)
                )
                wanted = {selected["id"], selected.get("policy", {}).get("source_session_id")}
                directories = {}
                for session in records["sessions"]:
                    if session["id"] not in wanted:
                        continue
                    directory = root / str(UUID(session["id"]))
                    directories[session["id"]] = directory
                    for name, rows in records.items():
                        selected_rows = (
                            [session]
                            if name == "sessions"
                            else rows
                            if name == "participants"
                            else [row for row in rows if row.get("session_id") == session["id"]]
                        )
                        write_text(
                            directory / f"{name}.jsonl", "".join(json.dumps(row) + "\n" for row in selected_rows)
                        )
            else:
                files = sorted(source.rglob("sessions.jsonl"))
                sessions = [one_row(path.parent, "sessions") for path in files]
                selected = _select_session(sessions, [], case, _selector(source, case))
                directories = {row["id"]: path.parent for row, path in zip(sessions, files, strict=True)}
        except LabError:
            raise
        except OSError, ValueError, KeyError, TypeError, BadZipFile:
            raise LabError("export_schema_unavailable", status="unavailable") from None
        yield selected, directories
