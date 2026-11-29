"""Neutral fixture annotations for synthetic hand edits; no live request uses this helper."""

import json
import re

from aiw_scoring.engine_runner import Response
from app.services.steps_smoke_transport import judge_answer


def fixture_judge_answer(body):
    reply = judge_answer(body)
    envelope = json.loads(reply.body)
    answer = json.loads(envelope["choices"][0]["message"]["content"])
    if "dil_hand_edits" in answer:
        text = "\n".join(message["content"] for message in json.loads(body)["messages"])
        ids = dict.fromkeys(re.findall(r"\*\*(R\d+)\*\*[^\n]*Person edit saved", text))
        answer["dil_hand_edits"] = [dict(act=act, effect="neither", tie=None) for act in ids]
    envelope["choices"][0]["message"]["content"] = json.dumps(answer)
    return Response(200, json.dumps(envelope).encode())
