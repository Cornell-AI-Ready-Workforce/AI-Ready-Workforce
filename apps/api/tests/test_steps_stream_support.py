import json
import threading
from collections import deque
from dataclasses import dataclass, field

from app.providers.llm_call_context import LLMCallContext
from app.services.steps_transport import StepsTransport, STEPS_JUDGE_ROUTE

TAIL = b', "stream": true, "stream_options": {"include_usage": true}}'
USAGE = {"prompt_tokens": 12, "completion_tokens": 7,
         "completion_tokens_details": {"reasoning_tokens": 3},
         "prompt_tokens_details": {"cached_tokens": 2}}
HEAD = b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n'
CONTEXT = LLMCallContext(tenant_id="tenant_a", purpose="steps_judge")


def body(schema="delegation_steps", effort="high", **extra):
    return json.dumps(dict(model=STEPS_JUDGE_ROUTE, metadata={"nonce": "synthetic-nonce"},
                           messages=[{"role": "user", "content": "synthetic-input"}],
                           reasoning_effort=effort,
                           response_format={"type": "json_schema", "json_schema": {"name": schema}},
                           **extra), indent=1).encode()


def event(delta=None, finish=None, usage=None, **extra):
    value = dict(model="synthetic-model", id="synthetic-id",
        choices=[] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish}],
        usage=usage)
    value.update(extra)
    return b'data: ' + json.dumps(value, ensure_ascii=False).encode() + b'\n\n'


def stream(content="synthetic-output", usage=USAGE, finish="stop"):
    return (event({"reasoning_content": "synthetic-reasoning"}) + event({"content": content})
            + event({}, finish) + (event(usage=usage) if usage is not None else b'') + b'data: [DONE]\n\n')


@dataclass
class Clock:
    now: float = 0.0

    def __call__(self):
        return self.now


@dataclass
class FakeSocket:
    clock: Clock
    pieces: deque
    timeout: float = 0.0
    closed: bool = False
    sent: bytearray = field(default_factory=bytearray)

    def settimeout(self, value):
        self.timeout = value

    def sendall(self, data):
        self.sent.extend(data)

    def recv_into(self, buffer):
        if not self.pieces:
            return 0
        delay, piece = self.pieces[0]
        if delay >= self.timeout:
            self.clock.now += self.timeout
            self.pieces[0] = (delay - self.timeout, piece)
            raise TimeoutError('synthetic-timeout')
        self.clock.now += delay
        self.pieces.popleft()
        if isinstance(piece, Exception):
            raise piece
        size = min(len(piece), len(buffer))
        buffer[:size] = piece[:size]
        if size < len(piece):
            self.pieces.appendleft((0, piece[size:]))
        return size

    def close(self):
        self.closed = True

    def request(self):
        head, _, data = bytes(self.sent).partition(b'\r\n\r\n')
        headers = {name.lower(): value for line in head.split(b'\r\n')[1:]
                   for name, value in [line.split(b': ', 1)]}
        return headers, data


class Route:
    def __init__(self, *attempts):
        self.clock = Clock()
        self.attempts = deque(attempts)
        self.sockets = []
        self.starts = []

    def __call__(self, end):
        self.starts.append(self.clock())
        sock = FakeSocket(self.clock, deque(self.attempts.popleft()))
        self.sockets.append(sock)
        return sock

    def transport(self, deadline=5000, progress=None):
        return StepsTransport(base_url="http://synthetic.invalid", api_key="synthetic-key",
            deadline=deadline, ownership_lost=threading.Event(), context=CONTEXT,
            monotonic=self.clock, connect=self, progress=progress)
