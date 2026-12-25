"""One persistent process per arm; only this process imports arm code."""

from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextlib import redirect_stdout, redirect_stderr
from contextvars import ContextVar
from importlib._bootstrap import _DeadlockError
import json
import logging
import os
import re
import sys
import socket
import signal
from pathlib import Path
from time import perf_counter
from threading import BoundedSemaphore

from sqlalchemy.exc import IntegrityError

from .diagnostics import database_error_detail
from .adapters import get_adapter
from .adapters.base import ArmContext
from .cases import Case, check_assertions, content_hash, input_hash
from .errors import LabError, safe_error_code
from .packets import pack_path
from .providers import ProviderFactory, install_transport_guard
from .runtime import build_runtime
from .storage import freeze_cached, freeze_path, write_json
from .trees import HARNESS_SCRIPTS, select_tree, verify_app_tree

ASSISTANT_DATABASE = ContextVar("prompt_lab_assistant_database", default=False)


def error_fields(error):
    if isinstance(error, LabError):
        return dict(status=error.status, failure_code=error.code, **({"detail": error.detail} if error.detail else {}))
    if isinstance(error, IntegrityError):
        detail = database_error_detail(error)
        return dict(status="failed", failure_code="IntegrityError", **({"detail": detail} if detail else {}))
    if isinstance(error, _DeadlockError):
        match = re.fullmatch(r"deadlock detected by _ModuleLock\('([^']+)'\) at \d+", str(error))
        if match and all(part.isidentifier() for part in match[1].split(".")):
            return dict(status="failed", failure_code="_DeadlockError", detail={"module": match[1]})
    if isinstance(error, ImportError):
        module = error.name
        name = getattr(error, "name_from", None)
        if (
            isinstance(module, str)
            and module.startswith("app.")
            and all(part.isidentifier() for part in module.split("."))
            and (name is None or isinstance(name, str) and name.isidentifier())
        ):
            return dict(
                status="unavailable",
                failure_code="arm_boundary_missing",
                detail={"module": module, **({"name": name} if name is not None else {})},
            )
    # Exception messages and pydantic errors can include participant text.
    return dict(status="failed", failure_code=safe_error_code(error))


def forbid_network(*args, **kwargs):
    raise LabError("dry_run_network_forbidden")


def forbid_database(*args, **kwargs):
    if not ASSISTANT_DATABASE.get():
        raise LabError("scratch_database_not_configured")


def context(case, config, guard):
    semaphore = config.setdefault("_semaphore", BoundedSemaphore(config["workers"]))
    factory = ProviderFactory(
        config["runtime"],
        case.agent,
        dry_run=config["dry_run"],
        guard=guard,
        semaphore=semaphore,
        arm=config["arm"],
        save_prompts=config.get("save_prompts", False),
    )
    return ArmContext(
        arm=config["arm"],
        tree=Path(config["tree"]),
        runtime=config["runtime"],
        provider_factory=factory,
        frozen_dir=Path(config["out"]) / "frozen",
        scratch_database_url=config.get("scratch_database_url") if case.agent == "assistant" else None,
        dry_run=config["dry_run"],
    )


def pack_hashes(case, ctx):
    path = pack_path(case, ctx)
    return (
        {str(file.relative_to(path)): content_hash(file) for file in sorted(path.rglob("*")) if file.is_file()}
        if path
        else {}
    )


def freeze_case(case, config, guard):
    ctx = context(case, config, guard)
    try:
        adapter = get_adapter(case.agent)
        identity = dict(
            freeze_version=9,
            production_sha=config["arm_sha"],
            input_sha256=input_hash(case),
            runtime=config["runtime"],
            pack_sha256=pack_hashes(case, ctx),
            dry_run=config["dry_run"],
            **({"save_prompts": True} if config.get("save_prompts") else {}),
        )
        path = freeze_path(ctx.frozen_dir, case.id, config["arm_sha"], identity["input_sha256"])

        def freeze():
            try:
                value = adapter.freeze(case, ctx)
            finally:
                ctx.provider_factory.drain()
                ctx.provider_factory.write_prompts(Path(config["out"]) / "prompts" / case.id / "freeze")
            verify_app_tree(ctx.tree)
            if ctx.provider_factory.failure_code:
                raise LabError(ctx.provider_factory.failure_code)
            return {"value": value, "calls": ctx.provider_factory.calls}

        cached = freeze_cached(path, identity, freeze)
        return dict(
            status="ok",
            path=str(path),
            input_sha256=identity["input_sha256"],
            calls=cached["calls"],
        )
    except Exception as error:
        result = {**error_fields(error), "calls": ctx.provider_factory.calls}
        if ctx.provider_factory.failure_code:
            result.update(status="harness_error", failure_code=ctx.provider_factory.failure_code)
        if result["failure_code"] == "guard_stopped":
            result["guard_reason"] = guard.reason
        return result


def run_item(case, repeat, frozen, config, guard, *, stopped=False):
    started = perf_counter()
    ctx = context(case, config, guard)
    result = dict(
        case_id=case.id,
        agent=case.agent,
        origin=case.origin,
        arm=config["arm"],
        repeat=repeat,
        arm_sha=config["arm_sha"],
        harness_sha=config["harness_sha"],
        pack_sha256={},
        status="ok",
        failure_code=None,
        output={},
        display=[],
        checks=[],
        calls=[],
        wall_ms=0,
    )
    try:
        if stopped:
            result["output"] = {"guard_reason": guard.reason}
            raise LabError("guard_stopped")
        if frozen["status"] != "ok":
            if frozen["failure_code"] == "guard_stopped":
                result["output"] = {"guard_reason": frozen["guard_reason"]}
            raise LabError(frozen["failure_code"], status=frozen["status"], detail=frozen.get("detail"))
        if input_hash(case) != frozen["input_sha256"]:
            raise LabError("input_changed_after_freeze", status="unavailable")
        result["pack_sha256"] = pack_hashes(case, ctx)
        stored = json.loads(Path(frozen["path"]).read_text())["frozen"]
        output = get_adapter(case.agent).run(case, stored["value"], ctx)
        verify_app_tree(ctx.tree)
        result.update(
            status=output.status, failure_code=output.failure_code, output=output.output, display=output.display
        )
        result["checks"] = check_assertions(output.output, case.expect.assertions)
        if ctx.provider_factory.failure_code:
            raise LabError(ctx.provider_factory.failure_code)
    except Exception as error:
        result.update(error_fields(error))
        if isinstance(error, LabError) and error.code == "guard_stopped":
            result["output"]["guard_reason"] = guard.reason
    ctx.provider_factory.drain()
    if ctx.provider_factory.failure_code:
        result.update(status="harness_error", failure_code=ctx.provider_factory.failure_code)
        if ctx.provider_factory.failure_code == "guard_stopped":
            result["output"]["guard_reason"] = guard.reason
    result.update(calls=ctx.provider_factory.calls, wall_ms=round((perf_counter() - started) * 1000))
    ctx.provider_factory.write_prompts(Path(config["out"]) / "prompts" / case.id / f"{config['arm']}-{repeat}")
    write_json(Path(config["out"]) / "results" / case.id / f"{config['arm']}-{repeat}.json", result)
    return result


def run_batch(cases, freezes, config, guard):
    items = iter((case, repeat) for case in cases for repeat in range(1, config["repeats"] + 1))
    rows, pending = [], {}
    with ThreadPoolExecutor(max_workers=config["workers"]) as pool:

        def schedule():
            while len(pending) < config["workers"]:
                item = next(items, None)
                if item is None:
                    return
                case, repeat = item
                if guard.stopped.is_set() or guard.model_mismatch.is_set():
                    rows.append(run_item(case, repeat, freezes[case.id], config, guard, stopped=True))
                else:
                    pending[pool.submit(run_item, case, repeat, freezes[case.id], config, guard)] = item

        schedule()
        while pending:
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                pending.pop(future)
                rows.append(future.result())
            schedule()
    return rows


def freeze_batch(cases, config, guard):
    value = {}
    for case in cases:
        if guard.reason:
            value[case.id] = dict(
                status="harness_error",
                failure_code="guard_stopped",
                guard_reason=guard.reason,
                calls=[],
            )
        else:
            value[case.id] = freeze_case(case, config, guard)
    return value


def worker_main(connection, tree, guard, environment, scratch=None, semaphore=None):
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    def cleanup():
        if event.contains(Engine, "before_cursor_execute", forbid_database):
            event.remove(Engine, "before_cursor_execute", forbid_database)
        if scratch:
            scratch.drop()

    # Library diagnostics can carry full provider requests. Only the pipe carries results.
    logging.disable(logging.CRITICAL)
    bindings = {
        "scratch.url": scratch.url if scratch else None,
        "scratch.owner_url": scratch.owner_url if scratch else None,
        "scratch.artifacts_dir": str(scratch.artifacts_dir) if scratch else None,
        "AIW_LITELLM_BASE_URL": os.environ.get("AIW_LITELLM_BASE_URL"),
        "AIW_LITELLM_API_KEY": os.environ.get("AIW_LITELLM_API_KEY"),
    }
    # Service workers cannot inherit another service's settings or the caller's test flags.
    for key in list(os.environ):
        if key.startswith("AIW_") and key != "AIW_TEST_ADMIN_URL":
            del os.environ[key]
    os.environ.update({key: row["value"] for key, row in environment["apply"].items()})
    for key, row in environment["lab"].items():
        value = row["value"]
        os.environ[key] = (bindings[value["binding"]] or value["default"]) if isinstance(value, dict) else value
    os.environ["LITELLM_MODE"] = "PRODUCTION"
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    sys.dont_write_bytecode = True
    with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
        previous_umask = os.umask(0o077)
        try:
            if scratch:

                def interrupted(signum, frame):
                    # Exit even if a provider thread is blocked; the parent also reclaims.
                    try:
                        cleanup()
                    finally:
                        os._exit(128 + signum)

                signal.signal(signal.SIGTERM, interrupted)
                signal.signal(signal.SIGINT, interrupted)
                scratch.create()
            import scripts

            scripts.__path__ = [str(HARNESS_SCRIPTS)]
            select_tree(Path(tree))
            import litellm.cost_calculator  # noqa: F401 - avoid SDK import-lock deadlocks in case threads

            if scratch:
                scratch.migrate(Path(tree))
            event.listen(Engine, "before_cursor_execute", forbid_database)
            connection.send({"status": "ready"})
            while True:
                command = connection.recv()
                action = command["action"]
                if action == "stop":
                    return
                if action == "runtime":
                    value = build_runtime(command["sha"], command["policy"], environment=command.get("environment"))
                else:
                    install_transport_guard(guard)
                    config = command["config"]
                    if semaphore is not None:
                        config["_semaphore"] = semaphore
                    config["scratch_database_url"] = scratch.url if scratch else None
                    if config["dry_run"]:
                        socket.socket.connect = forbid_network
                        socket.create_connection = forbid_network
                    cases = [Case.model_validate(row) for row in command["cases"]]
                    if action == "freeze":
                        value = freeze_batch(cases, config, guard)
                    else:
                        value = run_batch(cases, command["freezes"], config, guard)
                verify_app_tree(Path(tree))
                connection.send({"status": "ok", "value": value})
        except EOFError:
            pass
        except Exception as error:
            connection.send({"detail": None, **error_fields(error)})
        finally:
            try:
                cleanup()
            finally:
                os.umask(previous_umask)
                connection.close()
