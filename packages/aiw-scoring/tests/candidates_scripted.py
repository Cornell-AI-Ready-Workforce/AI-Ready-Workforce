"""Inert transport for row repair tests."""

import json

from aiw_scoring.engine_runner import Response


class Scripted:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.bodies = []

    def send(self, body):
        self.bodies.append(json.loads(body))
        content = json.dumps(next(self.replies))
        envelope = dict(choices=[dict(message=dict(content=content))])
        return Response(200, json.dumps(envelope).encode())
