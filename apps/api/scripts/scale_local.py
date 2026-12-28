"""Target boundaries for the disposable scale stack."""

from contextlib import contextmanager
import fcntl
import os
import re
import subprocess
from uuid import uuid4


def reject_libpq_overrides():
    for key in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE"):
        if key in os.environ:
            raise ValueError(f"Unset {key} before using the disposable scale database")


def require_local(kind: str, target: str) -> None:
    if kind == "docker":
        if not re.fullmatch(r"unix:///[^/].*", target):
            raise ValueError("Scale gate requires a local Docker Unix socket")
    elif kind == "database":
        from sqlalchemy.engine import make_url
        reject_libpq_overrides()
        url = make_url(target)
        if (url.drivername != "postgresql+psycopg" or url.username != "aiw_scale_runtime"
                or url.host != "postgres" or url.port != 5432 or url.database != "aiw_scale_gate" or url.query):
            raise ValueError("Scale services require the disposable Compose database and runtime role")
    elif kind in {"primary", "replica"}:
        scheme = "https?" if kind == "primary" else "http"
        if not re.fullmatch(scheme + r"://(?:localhost|127[.]0[.]0[.]1|\[::1\])(?::[0-9]+)?/?", target, re.I):
            raise ValueError("Batch API and web origins must use loopback without credentials or a path")
    else:
        raise ValueError("Unknown scale target")


@contextmanager
def local_stack(output, parser):
    reject_libpq_overrides()
    if output.exists() and not output.is_dir():
        parser.error(f"Use a new or empty --output directory. Existing output at {output}")
    output.mkdir(parents=True, exist_ok=True)
    fd = os.open(output, os.O_RDONLY)
    previous = {key: os.environ.get(key) for key in ("DOCKER_CONTEXT", "DOCKER_HOST", "AIW_SCALE_OWNER",
                                                      "AIW_SCALE_DB_PORT", "AIW_SCALE_RUNTIME_PASSWORD")}
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error(f"Another gate owns {output}")
        if any(output.iterdir()):
            parser.error(f"Use a new or empty --output directory. Existing output at {output}")
        endpoint = os.environ.get("DOCKER_HOST")
        if not endpoint or os.environ.get("DOCKER_CONTEXT"):
            endpoint = docker_output("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
        require_local("docker", endpoint)
        os.environ.pop("DOCKER_CONTEXT", None)
        os.environ["DOCKER_HOST"] = endpoint
        os.environ["AIW_SCALE_OWNER"] = uuid4().hex
        project = f"aiw-scale-{uuid4().hex}"
        check_project(project, starting=True)
        yield project
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        os.close(fd)


def docker_output(*args):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, check=True)
    return result.stdout.strip()


def check_project(project, *, starting):
    for kind in ("container", "network", "volume"):
        flags = ["--all"] if kind == "container" else []
        for selector in (f"label=com.docker.compose.project={project}", f"name={project}"):
            ids = docker_output(kind, "ls", *flags, "-q", "--filter", selector).split()
            if not ids:
                continue
            if starting:
                raise RuntimeError("Scale project already exists")
            labels = ".Config.Labels" if kind == "container" else ".Labels"
            owners = docker_output(kind, "inspect", "--format", '{{index ' + labels + ' "aiw.scale.owner"}}', *ids)
            if owners.splitlines() != [os.environ["AIW_SCALE_OWNER"]] * len(ids):
                raise RuntimeError("Refusing to remove resources owned by another run")
    if starting:
        for service in ("api", "app"):
            if docker_output("image", "ls", "-q", f"{project}-{service}"):
                raise RuntimeError("Scale image already exists")


def remove_project_images(project, run):
    first_error = None
    for service in ("api", "app"):
        image = f"{project}-{service}"
        try:
            result = subprocess.run(["docker", "image", "inspect", "--format",
                                     '{{index .Config.Labels "aiw.scale.owner"}}', image],
                                    capture_output=True, text=True)
            if result.returncode == 0:
                if result.stdout.strip() != os.environ["AIW_SCALE_OWNER"]:
                    raise RuntimeError("Refusing to remove an image owned by another run")
                run(["docker", "image", "rm", image])
            elif f"No such image: {image}" not in result.stderr:
                raise RuntimeError(f"Image inspect failed ({result.returncode}): {result.stderr.strip()}")
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            if first_error is None:
                first_error = exc
    if first_error is not None:
        raise first_error


def remove_driver(cidfile, name):
    cid = cidfile.read_text().strip()
    if not re.fullmatch("[0-9a-f]{64}", cid):
        raise RuntimeError("Invalid driver container ID")
    identity = '{{.Name}} {{index .Config.Labels "aiw.scale.owner"}}'
    result = subprocess.run(["docker", "container", "inspect", "--format", identity, cid],
                            capture_output=True, text=True)
    if result.returncode:
        # Docker --rm can finish before inspection or between inspection and removal.
        if f"No such container: {cid}" in result.stderr:
            return
        raise RuntimeError(f"Driver inspect failed ({result.returncode}): {result.stderr.strip()}")
    if result.stdout.strip() != f"/{name} {os.environ['AIW_SCALE_OWNER']}":
        raise RuntimeError("Refusing to remove a driver with the wrong name or owner")
    removed = subprocess.run(["docker", "rm", "-f", "-v", cid], capture_output=True, text=True)
    if removed.returncode and f"No such container: {cid}" not in removed.stderr:
        raise RuntimeError(f"Driver cleanup failed ({removed.returncode}): {removed.stderr.strip()}")
