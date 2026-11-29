import csv
from json import dumps, loads

import pytest

from app.providers import ProviderOutput
from app.providers.llm_call_context import EXCLUDED_SIM_LLM_CALL_CONTEXT
from test_session_segments import _segment


def test_csv_evaluation_groups_sorts_and_matches_coder_columns(tmp_path):
    from scripts.evaluate_session_segments import evaluate_csv
    source = tmp_path / "messages.csv"
    source.write_text('participant,task,candidate_turn,text\nP1,1,2,Thanks\nP1,2,1,Check the source.\nP1,1,1,Capacity is wrong. Check the source.\n')
    calls = []

    class Provider:
        def annotate_segments(self, prompt, **kwargs):
            calls.append(prompt)
            assert 'CANDIDATE_VISIBLE_SOURCES_JSON: []' in prompt
            messages = loads(prompt.split("CANDIDATE_MESSAGES_JSON: ")[1].splitlines()[0])
            assert all(message["preceding_assistant_output"] is None for message in messages)
            entries = []
            for message in messages:
                text = message["text"]
                segments = [] if text == "Thanks" else [_segment("Check the source.")]
                if text.startswith("Capacity"):
                    segments = [_segment("Capacity is wrong.", "Evaluate"), _segment("Check the source.", depends_on=0)]
                entries.append({"message_id": message["message_id"], "segments": segments})
            return ProviderOutput(content=dumps({"messages": entries}), model="test", provider="test", latency_ms=1)

    output = tmp_path / "segments.csv"
    evaluate_csv(source, output, provider=Provider(), context=EXCLUDED_SIM_LLM_CALL_CONTEXT)
    with output.open() as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        assert reader.fieldnames == ["participant", "task", "candidate_turn", "segment_index", "span_text", "function", "second_function_wanted", "goal", "audience", "constraint", "format", "source_named", "target"]
    assert len(calls) == 2
    assert [(row["task"], row["candidate_turn"], row["segment_index"]) for row in rows] == [("1", "1", "1"), ("1", "1", "2"), ("2", "1", "1")]
    assert all(row["second_function_wanted"] == "" and row["goal"] == "" for row in rows)


def test_csv_evaluation_rejects_duplicate_turns_before_calling_provider(tmp_path):
    from scripts.evaluate_session_segments import evaluate_csv
    source = tmp_path / "messages.csv"
    source.write_text('participant,task,candidate_turn,text\nP1,1,1,Check it.\nP1,1,1,Again.\n')
    with pytest.raises(ValueError, match="duplicate_candidate_turn"):
        evaluate_csv(source, tmp_path / "segments.csv", provider=None, context=None)


def test_csv_evaluation_invalid_output_repairs_once_without_partial_csv(tmp_path):
    from scripts.evaluate_session_segments import evaluate_csv
    source = tmp_path / "messages.csv"
    source.write_text('participant,task,candidate_turn,text\nP1,1,1,Check it.\n')
    output = tmp_path / "segments.csv"
    calls = []

    class Provider:
        def annotate_segments(self, prompt, **kwargs):
            calls.append(prompt)
            return ProviderOutput(content="invalid", model="test", provider="test", latency_ms=1)

    with pytest.raises(ValueError):
        evaluate_csv(source, output, provider=Provider(), context=None)
    assert len(calls) == 2
    assert not output.exists()


def test_csv_cli_uses_configured_provider_with_tenant_principal(client, tmp_path, monkeypatch):
    import sys
    from app.core.config import get_settings
    from app.providers import registry
    from scripts.evaluate_session_segments import main
    monkeypatch.setattr(get_settings(), "model_provider", "smoke")
    monkeypatch.setattr(registry, "_provider_cache", {})
    source = tmp_path / "messages.csv"
    source.write_text('participant,task,candidate_turn,text\nP1,1,1,Read the memo.\n')
    output = tmp_path / "segments.csv"
    monkeypatch.setattr(sys, "argv", ["evaluate_session_segments.py", str(source), "--output", str(output), "--tenant-id", "tenant_a"])
    assert main() == 0
    with output.open() as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 1
    assert rows[0]["span_text"] == "Read the memo."
