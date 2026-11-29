"""Print after-minus-before p50/p95 score phases for two matched load.json reports."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.scale_replay_report import compare_reports, paired_model_differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    try:
        reports = [json.loads(path.read_text()) for path in (args.before, args.after)]
        revisions = []
        for label, report in zip(("before", "after"), reports):
            assumptions = report.get("worker_model_assumptions") if isinstance(report, dict) else None
            revision = assumptions.get("revision") if isinstance(assumptions, dict) else None
            if not isinstance(revision, str) or not revision.strip():
                raise ValueError(f"{label} report missing revision at worker_model_assumptions.revision")
            dirty = assumptions.get("dirty")
            if not isinstance(dirty, bool):
                raise ValueError(f"{label} report missing boolean dirty flag at worker_model_assumptions.dirty")
            if dirty:
                raise ValueError(f"{label} report is from a dirty working tree")
            revisions.append(revision)
        differences = compare_reports(*(report["score_replay"] for report in reports))
        paired = paired_model_differences(*(report["score_replay"] for report in reports))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(f"Before revision: {revisions[0]}\nAfter revision: {revisions[1]}")
    print("Queue-order-dependent phases: queue_wait, time_to_feedback_served, total.")
    print("| Phase (after - before) | p50 ms | p95 ms |\n| --- | ---: | ---: |")
    for phase, values in differences.items():
        print(f"| {phase} | {values['p50_ms']:.3f} | {values['p95_ms']:.3f} |")
    print("\n| Paired target delta (after - before) | Targets | Median ms | p95 ms |\n| --- | ---: | ---: | ---: |")
    for phase, values in paired.items():
        print(f"| {phase} | {values['count']} | {values['median_ms']:.3f} | {values['p95_ms']:.3f} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
