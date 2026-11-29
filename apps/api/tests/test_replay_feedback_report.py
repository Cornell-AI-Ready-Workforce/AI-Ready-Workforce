from scripts.replay_feedback_report import replay_report


def test_report_aggregates_three_replies_without_printing_their_text():
    texts = [
        "Check the draft. The plan was reviewed.",
        "You hired a candidate. We reject hiring and remain confident.",
        "Use robust checks. The rubric was carefully written. Confidence helps you advance. Scores, levels, candidates, rubrics.",
    ]
    report = replay_report(texts)
    assert report == "\n".join([
        "Replies: 3", "Sentences: 8", "Mean words per sentence: 4.12",
        "Sentences within word limit: 8/8 (100.00%)", "Passive-voice sentences (heuristic): 2",
        "Sentences with filler: 1", "Word counts:",
        "hire: 0", "hires: 0", "hired: 1", "hiring: 1", "reject: 1", "rejects: 0", "rejected: 0", "rejecting: 0",
        "advance: 1", "advanced: 0", "confidence: 1", "confident: 1", "confidently: 0", "score: 0", "scores: 1", "rubric: 1", "rubrics: 1",
        "candidate: 1", "candidates: 1", "level: 0", "levels: 1",
    ])
    assert all(text not in report for text in texts)
