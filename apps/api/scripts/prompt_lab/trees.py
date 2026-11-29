import hashlib
import importlib
from pathlib import Path
import re
import subprocess
import sys

from .errors import LabError

HARNESS_SCRIPTS = Path(__file__).resolve().parents[1]


def git(repo: Path, *args) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if result.returncode:
        raise LabError("git_operation_failed")
    return result.stdout.strip()


def resolve_ref(repo: Path, ref: str, *, production=False) -> str:
    if production and not re.fullmatch(r"[a-fA-F0-9]{7,40}", ref):
        raise LabError("production_sha_required")
    return git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")


def prepare_tree(repo: Path, sha: str) -> Path:
    common = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    tree = common.parent / ".claude" / "worktrees" / f"lab-{sha[:12]}"
    if tree.exists():
        if git(tree, "rev-parse", "HEAD") != sha or git(tree, "status", "--porcelain", "--untracked-files=all"):
            raise LabError("dirty_arm_tree")
    else:
        tree.parent.mkdir(parents=True, exist_ok=True)
        git(repo, "worktree", "add", "--detach", str(tree), sha)
    return tree


def check_environment(harness: Path, tree: Path):
    hashes = {}
    for label, root in (("harness", harness), ("arm", tree)):
        path = root / "uv.lock"
        if not path.is_file():
            raise LabError("dependency_lock_missing")
        hashes[label] = hashlib.sha256(path.read_bytes()).hexdigest()
    if hashes["harness"] != hashes["arm"]:
        raise LabError("dependency_env_mismatch", detail=hashes)


def verify_app_tree(tree: Path):
    api = (tree / "apps" / "api").resolve()
    for name, module in list(sys.modules.items()):
        is_app = name == "app" or name.startswith("app.")
        is_scripts = name == "scripts" or name.startswith("scripts.")
        if is_app or is_scripts:
            filename = getattr(module, "__file__", None)
            paths = [filename] if filename else list(getattr(module, "__path__", []))
            root = api / "app" if is_app else HARNESS_SCRIPTS
            if not paths or any(not Path(path).resolve().is_relative_to(root) for path in paths):
                raise LabError("wrong_api_tree" if is_app else "wrong_scripts_tree", detail={"module": name})


def select_tree(tree: Path):
    api = (tree / "apps" / "api").resolve()
    if not (api / "app").is_dir():
        raise LabError("api_tree_missing")
    sys.path.insert(0, str(api))
    importlib.invalidate_caches()
    importlib.import_module("app")
    verify_app_tree(tree)
