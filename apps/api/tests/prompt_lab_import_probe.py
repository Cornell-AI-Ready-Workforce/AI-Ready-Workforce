"""Cold worker probe with synthetic exports and an offline completion boundary."""

import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace


def main():
    payload = json.loads(sys.stdin.read())
    import_threads, forbidden_io = [], []

    def audit(event, args):
        if event in {"socket.connect", "socket.getaddrinfo"} or (
            event == "open" and isinstance(args[0], str) and Path(args[0]).name in {".env", ".env.local"}
        ):
            forbidden_io.append(event)
            raise AssertionError("cold probe must not use network or dotenv files")
        if event == "import" and args[0].split(".")[0] == "litellm":
            import_threads.append(
                [
                    threading.current_thread() is threading.main_thread(),
                    os.environ.get("LITELLM_MODE"),
                    os.environ.get("LITELLM_LOCAL_MODEL_COST_MAP"),
                ]
            )

    sys.addaudithook(audit)
    from scripts.prompt_lab import worker
    from scripts.prompt_lab.guard import RateLimitGuard
    from prompt_lab_fixtures import offline_completion
    import multiprocessing

    def sdk_state():
        required = ("litellm", "litellm.rust_bridge.catalog", "litellm.cost_calculator", "litellm.exceptions")
        return all(name in sys.modules and not sys.modules[name].__spec__._initializing for name in required)

    select = worker.select_tree

    def select_tree(tree):
        select(tree)
        from app.providers import litellm_provider

        litellm_provider._default_completion_fn = offline_completion

    worker.select_tree = select_tree
    run_item = worker.run_item
    case_states = []
    # Start the first wave together while app modules are still cold.
    barrier = threading.Barrier(payload["config"]["workers"], timeout=15)
    lock = threading.Lock()

    def run(*args, **kwargs):
        with lock:
            case_states.append(sdk_state())
            first_wave = len(case_states) <= barrier.parties
        if first_wave:
            barrier.wait()
        return run_item(*args, **kwargs)

    worker.run_item = run
    messages, ready = [], []

    def send(message):
        if message["status"] == "ready":
            ready.append(
                dict(
                    complete=sdk_state(),
                    import_threads=import_threads.copy(),
                    mode=os.environ.get("LITELLM_MODE"),
                    local_cost_map=os.environ.get("LITELLM_LOCAL_MODEL_COST_MAP"),
                )
            )
        if message["status"] == "ok":
            message = {
                **message,
                "value": [
                    {key: row.get(key) for key in ("agent", "status", "failure_code", "detail")}
                    | {"calls": len(row["calls"])}
                    for row in message["value"]
                ],
            }
        messages.append(message)

    commands = iter(
        [
            dict(action="run", config=payload["config"], cases=payload["cases"], freezes=payload["freezes"]),
            dict(action="stop"),
        ]
    )
    connection = SimpleNamespace(send=send, recv=lambda: next(commands), close=lambda: None)
    worker.worker_main(
        connection,
        payload["config"]["tree"],
        RateLimitGuard(multiprocessing.get_context("spawn")),
        environment=payload["environment"],
    )
    print(json.dumps(dict(messages=messages, ready=ready, case_states=case_states, forbidden_io=forbidden_io)))


if __name__ == "__main__":
    main()
