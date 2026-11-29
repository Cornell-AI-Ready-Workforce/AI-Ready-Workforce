from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

OUTPUT_COLUMNS = [
    "participant", "task", "candidate_turn", "segment_index", "span_text", "function",
    "second_function_wanted", "goal", "audience", "constraint", "format", "source_named", "target",
]


def evaluate_csv(source: Path, output: Path, *, provider, context) -> None:
    from app.services.session_segments import annotate_messages

    groups = defaultdict(list)
    seen = set()
    with source.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not {"participant", "task", "candidate_turn", "text"}.issubset(reader.fieldnames or []):
            raise ValueError("participant_task_candidate_turn_text_columns_required")
        for row in reader:
            if any(row.get(key) is None for key in ("participant", "task", "candidate_turn", "text")):
                raise ValueError("incomplete_message_row")
            turn = int(row["candidate_turn"])
            identity = (row["participant"], row["task"], turn)
            if identity in seen:
                raise ValueError("duplicate_candidate_turn")
            seen.add(identity)
            groups[identity[:2]].append(row)
    output_rows = []
    for (participant, task), rows in groups.items():
        rows.sort(key=lambda row: int(row["candidate_turn"]))
        messages = [dict(message_id=row["candidate_turn"], text=row["text"], preceding_assistant_output=None)
                    for row in rows]
        segments = annotate_messages(messages, [], provider=provider, context=context)
        indexes = defaultdict(int)
        for segment in segments:
            turn = segment["message_id"]
            indexes[turn] += 1
            output_rows.append(dict(
                participant=participant, task=task, candidate_turn=turn, segment_index=indexes[turn],
                span_text=segment["span_text"], function=segment["function"], second_function_wanted="",
                **{key: value or "" for key, value in segment["attributes"].items()},
            ))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_COLUMNS, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(output_rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate the research segment prompt against candidate-message CSV.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, default=Path("segments.csv"))
    parser.add_argument("--tenant-id", required=True)
    args = parser.parse_args()

    from app.core.principal_context import PrincipalContext, with_principal
    from app.providers import get_evaluator_provider
    from app.providers.llm_call_context import LLMCallContext

    principal = PrincipalContext(tenant_id=args.tenant_id, user_id="segment_csv_evaluation", actor_type="worker")
    with with_principal(principal):
        try:
            provider = get_evaluator_provider(tenant_id=principal.tenant_id)
            evaluate_csv(args.input, args.output, provider=provider,
                         context=LLMCallContext(tenant_id=principal.tenant_id, purpose="research_segments_offline"))
        except Exception as exc:
            print(f"segment_csv_evaluation_failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
