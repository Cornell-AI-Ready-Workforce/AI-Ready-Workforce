from typing import Literal, cast

from app.schemas.feedback_chat import FeedbackChatMessage, FeedbackQuotedSpan


def _public_message(row, quoted_spans=None) -> FeedbackChatMessage:
    # Browser string offsets use UTF-16 code units, not Python code points.
    spans = [FeedbackQuotedSpan(**{key: len(row.text[:value].encode("utf-16-le")) // 2 for key, value in span.items()})
             for span in quoted_spans or []]
    return FeedbackChatMessage(
        id=row.id, role=cast(Literal["candidate", "assistant"], row.role),
        text=None if row.status == "failed" else row.text, status=row.status, created_at=row.created_at, quoted_spans=spans,
    )


