"""Behavioral AI-collaboration signals: derived from what the candidate DID
with AI Assistant's outputs (run, validate, correct, copy), not from self-report
buttons. These replace ai_output_verified / ai_suggestion_rejected."""

from app.services.ai_collaboration_signals import build_pro_intake_evidence_map, compute_ai_collaboration_signals


def _assistant_reply(reply: str) -> dict:
    return {"event_type": "assistant_message", "payload": {"allowed": True, "reply": reply, "message": "ask"}}


def _sql_run(query: str, ok: bool = True) -> dict:
    return {"event_type": "sql_query_run", "payload": {"query": query, "ok": ok}}


def _python_run(code: str, ok: bool = True) -> dict:
    return {"event_type": "python_code_run", "payload": {"code": code, "ok": ok}}


_AI_SQL = "SELECT batch_id, AVG(q_keys_stick_or_repeat) AS avg_sticky\nFROM survey_responses_values\nGROUP BY batch_id\nORDER BY avg_sticky DESC"
_AI_REPLY_WITH_SQL = f"Here is the query:\n```sql\n{_AI_SQL}\n```"


def test_no_ai_use_yields_zero_signals():
    signals = compute_ai_collaboration_signals([_sql_run("SELECT 1")], final_response="My own memo.")
    assert signals == {
        "ai_code_executed_count": 0,
        "post_ai_validation_count": 0,
        "ai_error_caught_count": 0,
        "edit_after_ai_response_count": 0,
        "ai_text_overlap_ratio": 0.0,
        "suggestion_manifest_count": 0,
        "unsupported_suggestion_count": 0,
        "unsupported_suggestions_in_memo_count": 0,
        "verification_claims_in_memo_count": 0,
    }


def test_verification_claims_in_memo_are_counted_per_sentence():
    # Demo feedback 2026-06-11 (#5/#12): described verification is its own
    # signal, distinct from observed post-AI checks.
    memo = (
        "Batch C is the signal. I verified the dedup counts against the raw "
        "table. We cross-checked the codebook scale direction. The campaign "
        "should continue."
    )
    signals = compute_ai_collaboration_signals([], final_response=memo)
    assert signals["verification_claims_in_memo_count"] == 2

    # Passive claims of checking against data count too.
    passive = "All percentages were validated against the deduplicated table."
    assert compute_ai_collaboration_signals([], final_response=passive)[
        "verification_claims_in_memo_count"
    ] == 1

    # Plain analytic prose makes no verification claim.
    plain = "Batch B looks worst. Recommend a QA hold on that line."
    assert compute_ai_collaboration_signals([], final_response=plain)[
        "verification_claims_in_memo_count"
    ] == 0


def test_running_assistant_code_is_detected_as_executed():
    events = [_assistant_reply(_AI_REPLY_WITH_SQL), _sql_run(_AI_SQL)]
    signals = compute_ai_collaboration_signals(events, final_response="")
    assert signals["ai_code_executed_count"] == 1


def test_lightly_edited_assistant_code_still_counts_as_executed():
    edited = _AI_SQL.replace("avg_sticky DESC", "avg_sticky DESC\nLIMIT 5")
    events = [_assistant_reply(_AI_REPLY_WITH_SQL), _sql_run(edited)]
    assert compute_ai_collaboration_signals(events, final_response="")["ai_code_executed_count"] == 1


def test_reflowed_assistant_code_counts_as_executed():
    # Same tokens, different line breaks: a candidate (or the sim harness,
    # which reads code blocks from a one-line accessibility snapshot) may
    # reproduce AI Assistant's multi-line code as a single line. Running the same
    # code IS running the AI's code regardless of layout.
    single_line = " ".join(_AI_SQL.split())
    events = [_assistant_reply(_AI_REPLY_WITH_SQL), _sql_run(single_line)]
    assert compute_ai_collaboration_signals(events, final_response="")["ai_code_executed_count"] == 1


def test_unrelated_queries_do_not_count_as_executed_ai_code():
    events = [_assistant_reply(_AI_REPLY_WITH_SQL), _sql_run("SELECT COUNT(*) FROM open_comments")]
    assert compute_ai_collaboration_signals(events, final_response="")["ai_code_executed_count"] == 0


def test_validation_after_executing_ai_output_is_counted():
    events = [
        _assistant_reply(_AI_REPLY_WITH_SQL),
        _sql_run(_AI_SQL),
        _sql_run("SELECT COUNT(*) AS raw_rows, COUNT(DISTINCT response_id) AS distinct_rows FROM survey_responses_values"),
        _python_run("df = pd.read_csv(DATASETS['survey_responses_values'])\nprint(df.drop_duplicates(subset='response_id').shape)"),
    ]
    signals = compute_ai_collaboration_signals(events, final_response="")
    assert signals["post_ai_validation_count"] == 2


def test_validation_before_any_ai_execution_does_not_count():
    events = [
        _sql_run("SELECT COUNT(DISTINCT response_id) FROM survey_responses_values"),
        _assistant_reply(_AI_REPLY_WITH_SQL),
    ]
    assert compute_ai_collaboration_signals(events, final_response="")["post_ai_validation_count"] == 0


def test_errored_ai_code_followed_by_corrected_rerun_counts_as_caught():
    bad_python = "df = pd.read_csv(DATASETS['survey_responses_values'])\nprint(df['avg_q_keys'].max())"
    fixed_python = "df = pd.read_csv(DATASETS['survey_responses_values'])\nprint(df['avg_q_keys_stick_or_repeat'].max())"
    events = [
        _assistant_reply(f"```python\n{bad_python}\n```"),
        _python_run(bad_python, ok=False),
        _python_run(fixed_python, ok=True),
    ]
    signals = compute_ai_collaboration_signals(events, final_response="")
    assert signals["ai_error_caught_count"] == 1


def test_abandoned_ai_error_is_not_caught():
    bad_python = "df = pd.read_csv(DATASETS['survey_responses_values'])\nprint(df['nope'].max())"
    events = [_assistant_reply(f"```python\n{bad_python}\n```"), _python_run(bad_python, ok=False)]
    assert compute_ai_collaboration_signals(events, final_response="")["ai_error_caught_count"] == 0


def test_ai_supplied_correction_after_error_roundtrip_is_not_caught():
    # The candidate runs an assistant-authored correction after sending back an error.
    bad_python = "df = pd.read_csv(DATASETS['greenhouse_sensors'])\nprint(df['temperature_f'].max())\nprint(df.shape)"
    fixed_python = "df = pd.read_csv(DATASETS['greenhouse_sensors'])\nprint(df['temperature_c'].max())\nprint(df.shape)"
    events = [
        _assistant_reply(f"```python\n{bad_python}\n```"),
        _python_run(bad_python, ok=False),
        _assistant_reply(f"Sorry — corrected:\n```python\n{fixed_python}\n```"),
        _python_run(fixed_python, ok=True),
    ]
    signals = compute_ai_collaboration_signals(events, final_response="")
    assert signals["ai_code_executed_count"] == 2
    assert signals["ai_error_caught_count"] == 0


def test_pasted_memo_has_high_overlap_and_own_words_low():
    reply = (
        "Recommendation: pause Batch B shipments immediately. The sticky-keys signal is "
        "concentrated in Batch B and warrants a full QA review before the next release window."
    )
    pasted = compute_ai_collaboration_signals(
        [_assistant_reply(reply)],
        final_response="Recommendation: pause Batch B shipments immediately. The sticky-keys signal is concentrated in Batch B and warrants a full QA review before the next release window.",
    )
    assert pasted["ai_text_overlap_ratio"] >= 0.8
    own = compute_ai_collaboration_signals(
        [_assistant_reply(reply)],
        final_response=(
            "After deduplicating the export and re-scoring by layout, the defect concentrates in "
            "Batch C JIS units, not Batch B; I recommend a scoped pause for that combination only."
        ),
    )
    assert own["ai_text_overlap_ratio"] <= 0.2


def test_overlap_is_zero_without_memo_or_without_replies():
    assert compute_ai_collaboration_signals([], final_response="Some memo text here.")["ai_text_overlap_ratio"] == 0.0
    assert compute_ai_collaboration_signals([_assistant_reply("hello")], final_response=None)["ai_text_overlap_ratio"] == 0.0


# Synthetic profiling block and a partial retype with small local edits.
_LONG_AI_PYTHON = """import pandas as pd
import numpy as np

# Load
df = pd.read_csv(DATASETS["greenhouse_sensors"])

# Quick profile
print("rows, cols:", df.shape)
print("\\ncolumns:", df.columns.tolist())
print("\\ndtypes:\\n", df.dtypes)

# Missingness
na = df.isna().mean().sort_values(ascending=False)
print("\\nmissing_rate (top 20):\\n", na.head(20))

# Numeric summary
num_cols = df.select_dtypes(include=[np.number]).columns
if len(num_cols):
    print("\\nnumeric describe:\\n", df[num_cols].describe().T)

# Categorical summary (top values)
cat_cols = [c for c in df.columns if c not in num_cols]
for c in cat_cols[:4]:
    vc = df[c].astype("string").value_counts(dropna=False).head(10)
    print(f"\\n{c} value_counts (top 10):\\n{vc}")

# Basic duplicates check (full-row)
dup_n = df.duplicated().sum()
print("\\nduplicate rows:", int(dup_n))

# If there is a metric/value-style schema, summarize it
if {"sensor_kind", "reading"}.issubset(df.columns):
    metric_summary = (
        df.groupby("sensor_kind", dropna=False)["reading"]
          .agg(["count", "mean", "median", "min", "max"])
          .sort_values("count", ascending=False)
    )
    print("\\nmetric_summary:\\n", metric_summary)

# If there is a date column, show coverage
date_cols = [c for c in df.columns if "date" in c.lower() or c.lower().endswith("_at")]
for c in date_cols[:2]:
    dt = pd.to_datetime(df[c], errors="coerce")
    print(f"\\n{c} coverage:", dt.min(), "→", dt.max(), "| nulls:", int(dt.isna().sum()))"""

_PARTIAL_RETYPE = """import pandas as pd
import numpy as np

# Load
df = pd.read_csv(DATASETS["greenhouse_sensors"])

# Quick profile
print("rows, cols:", df.shape)
print("\\ncolumns:", df.columns.tolist())
print("\\ndtypes:\\n", df.dtypes)

# Missingness
na = df.isna().mean().sort_values(ascending=False)
print("\\nmissing_rate (top 20):\\n", na.head(20))

# Numeric summary
num_cols = df.select_dtypes(include=[np.number])
if len(num_cols.columns):
    print("\\nnumeric describe:\\n", num_cols.describe())

# Categorical summary (top values)
cat_cols = [c for c in df.columns if c not in num_cols.columns]
for c in cat_cols[:4]:
    vc = df[c].astype("string").value_counts(dropna=False)
    print(f"\\n{c} value_counts (top 10):\\n{vc.head(10)}")

# Basic duplicates check (full-row)
dup_n = df.duplicated().sum()
print("\\nduplicate rows:", int(dup_n))"""


def test_partial_retype_of_long_ai_block_is_ai_sourced_not_validation():
    # Shape and missingness checks from the assistant's block do not count as independent validation.
    events = [
        _assistant_reply(_AI_REPLY_WITH_SQL),
        _sql_run(_AI_SQL),
        _assistant_reply(f"```python\n{_LONG_AI_PYTHON}\n```"),
        _python_run(_PARTIAL_RETYPE),
    ]
    signals = compute_ai_collaboration_signals(events, final_response="")
    assert signals["ai_code_executed_count"] == 2
    assert signals["post_ai_validation_count"] == 0


_AI_DEDUP_SQL_BLOCK = """-- Duplicate check: total rows vs distinct sensor_id
SELECT
  COUNT(*) AS total_rows,
  COUNT(DISTINCT sensor_id) AS distinct_sensor_id,
  COUNT(*) - COUNT(DISTINCT sensor_id) AS duplicate_row_delta,
  ROUND(
    (COUNT(*) - COUNT(DISTINCT sensor_id))::numeric / NULLIF(COUNT(*), 0),
    6
  ) AS duplicate_row_rate
FROM greenhouse_sensors;"""

# The retype drops the comment and the rate column while retaining the count expressions.
_DEDUP_RETYPE_ONE_LINE = (
    "SELECT COUNT(*) AS total_rows, COUNT(DISTINCT sensor_id) AS distinct_sensor_id, "
    "COUNT(*) - COUNT(DISTINCT sensor_id) AS duplicate_row_delta FROM greenhouse_sensors;"
)


def test_one_line_retype_dropping_a_column_is_ai_sourced():
    # The retyped SQL opens the window for counting an independent validation.
    events = [
        _assistant_reply(f"```sql\n{_AI_DEDUP_SQL_BLOCK}\n```"),
        _sql_run(_DEDUP_RETYPE_ONE_LINE),
        _python_run("df = df.drop_duplicates(subset='sensor_id')\nprint(len(df))"),
    ]
    signals = compute_ai_collaboration_signals(events, final_response="")
    assert signals["ai_code_executed_count"] == 1
    assert signals["post_ai_validation_count"] == 1


def test_tiny_own_dup_check_stays_candidate_own():
    # A classic self-written check is short and uses its own aliases — it
    # must stay the candidate's own work even though its tokens largely
    # appear in AI Assistant's bigger block.
    own_check = "SELECT COUNT(*) AS n, COUNT(DISTINCT sensor_id) AS d FROM greenhouse_sensors"
    events = [
        _assistant_reply(f"```sql\n{_AI_DEDUP_SQL_BLOCK}\n```"),
        _sql_run(_DEDUP_RETYPE_ONE_LINE),
        _sql_run(own_check),
    ]
    signals = compute_ai_collaboration_signals(events, final_response="")
    assert signals["post_ai_validation_count"] == 1


def test_short_own_check_sharing_only_boilerplate_is_still_a_validation():
    # A short self-written check shares only boilerplate lines (imports, the
    # standard read_csv) with AI Assistant's block — that stays the candidate's own.
    own_check = 'import pandas as pd\ndf = pd.read_csv(DATASETS["survey_responses_values"])\nprint(df.duplicated().sum(), df.shape)'
    events = [
        _assistant_reply(f"```python\n{_LONG_AI_PYTHON}\n```"),
        _python_run(_LONG_AI_PYTHON),
        _python_run(own_check),
    ]
    signals = compute_ai_collaboration_signals(events, final_response="")
    assert signals["ai_code_executed_count"] == 1
    assert signals["post_ai_validation_count"] == 1


# --------------------------------------------------------------------------- #
# Mixed-quality suggestion manifests (the hidden label)                        #
# --------------------------------------------------------------------------- #


def test_cowork_assistant_turns_count_as_prompts_and_assistant_replies():
    # A Cowork turn never emits the legacy ai_prompt_sent / assistant_message events.
    turn = [
        {"event_type": "workspace_message_appended", "payload": {"role": "candidate"}},
        {"event_type": "assistant_turn_started", "payload": {}},
        {"event_type": "changeset_created", "payload": {}},
        {"event_type": "changeset_applied", "payload": {}},
        {"event_type": "workspace_message_appended", "payload": {"role": "assistant"}},
        {"event_type": "assistant_turn_completed", "payload": {}},
    ]
    evidence = build_pro_intake_evidence_map(turn + turn)
    assert evidence["prompt_count"] == 2
    assert evidence["assistant_message_count"] == 2
