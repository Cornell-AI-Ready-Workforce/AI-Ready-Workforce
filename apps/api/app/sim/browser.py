"""A thin wrapper over the ``playwright-cli`` daemon for one named browser session.

``playwright-cli`` keeps a persistent browser per ``-s=<session>`` name, so two
sessions (``candidate`` and ``employer``) give us blinded isolation. ``snapshot``
writes an accessibility-tree ``.yml`` file and prints a ``[Snapshot](path)`` link;
most action commands auto-capture one too. This wrapper runs commands, recovers the
snapshot path from stdout (or captures one explicitly), and returns the parsed view.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.sim.snapshot import Snapshot, parse_snapshot

_SNAPSHOT_LINK_RE = re.compile(r"\[Snapshot\]\(([^)]+\.ya?ml)\)")
# playwright-cli >= 0.1.14 prints the snapshot inline as a fenced yaml block.
_INLINE_SNAPSHOT_RE = re.compile(r"#+ Snapshot\s*\n```yaml\n(.*?)\n?```", re.DOTALL)
_NAVIGATION_ERROR_RE = re.compile(r"^#+ Error\b", re.M)
_NVM_FALLBACK = Path.home() / ".nvm/versions/node/v24.13.0/bin/playwright-cli"
_RESULT_CLIP = 700


class BrowserError(RuntimeError):
    """Raised when the browser CLI fails in a way the loop must surface."""


@dataclass
class CliResult:
    args: list[str]
    returncode: int
    stdout: str
    stderr: str
    snapshot_path: str | None
    snapshot_text: str | None = None

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def result_text(self) -> str:
        """Concise action outcome for the decider's RESULT block (no snapshot noise)."""
        text = _SNAPSHOT_LINK_RE.sub("", self.stdout)
        text = _INLINE_SNAPSHOT_RE.sub("", text)
        text = re.sub(r"^#+ Snapshot\s*$", "", text, flags=re.MULTILINE)
        text = text.strip()
        if self.stderr.strip():
            text = (text + "\n" + self.stderr.strip()).strip()
        if len(text) > _RESULT_CLIP:
            text = text[:_RESULT_CLIP].rstrip() + "…"
        return text


def _resolve_cli(cli_path: str | None) -> str:
    if cli_path:
        return cli_path
    found = shutil.which("playwright-cli")
    if found:
        return found
    if _NVM_FALLBACK.exists():
        return str(_NVM_FALLBACK)
    raise BrowserError(
        "playwright-cli not found on PATH. Install @playwright/cli or set "
        "AIW_SIM_PLAYWRIGHT_CLI to its path."
    )


class BrowserSession:
    """One persistent ``playwright-cli`` browser, addressed by session name."""

    def __init__(
        self,
        session_name: str,
        *,
        cli_path: str | None = None,
        cwd: str | Path | None = None,
        viewport: tuple[int, int] | None = (1920, 1080),
        command_timeout: float = 60.0,
        headed: bool = False,
        browser: str | None = None,
    ) -> None:
        # macOS caps Unix-socket paths at ~104 bytes; the session name lands inside
        # a long temp path, so keep it short to avoid `listen EINVAL`.
        self.session_name = session_name[:16]
        self.cli = _resolve_cli(cli_path)
        self.cwd = Path(cwd) if cwd else Path.cwd()
        self.viewport = viewport
        self.command_timeout = command_timeout
        self.headed = headed
        self.browser = browser
        self._opened = False

    def _run(self, args: list[str], *, timeout: float | None = None) -> CliResult:
        cmd = [self.cli, f"-s={self.session_name}", *args]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                cwd=str(self.cwd),
                timeout=timeout or self.command_timeout,
            )
        except subprocess.TimeoutExpired as exc:  # pragma: no cover - timing dependent
            raise BrowserError(f"playwright-cli timed out: {' '.join(args)}") from exc
        return self._build_result(
            args=args,
            returncode=proc.returncode,
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
        )

    @staticmethod
    def _build_result(*, args: list[str], returncode: int, stdout: str, stderr: str) -> CliResult:
        link = _SNAPSHOT_LINK_RE.search(stdout)
        inline = _INLINE_SNAPSHOT_RE.search(stdout)
        return CliResult(
            args=args,
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
            snapshot_path=link.group(1) if link else None,
            snapshot_text=inline.group(1) if inline and inline.group(1).strip() else None,
        )

    # -- lifecycle ---------------------------------------------------------- #

    def open(self, url: str = "about:blank") -> None:
        args = ["open", url]
        if self.headed:
            args.append("--headed")
        if self.browser:
            args.append(f"--browser={self.browser}")
        result = self._run(args, timeout=90.0)
        # The CLI can launch the daemon and still fail (nav error, nonzero
        # exit), so mark the session closable before any raise below.
        self._opened = True
        if not result.ok and "already" not in (result.stderr + result.stdout).lower():
            raise BrowserError(f"failed to open browser session: {result.stderr or result.stdout}")
        self._raise_navigation_error(result)
        if self.viewport is not None:  # None = track the real window (headed watching)
            self._run(["resize", str(self.viewport[0]), str(self.viewport[1])])

    def close(self) -> None:
        if self._opened:
            self._run(["close"])
            self._opened = False

    # -- navigation + capture ---------------------------------------------- #

    def goto(self, url: str) -> Snapshot:
        if not self._opened:
            self.open(url)
        else:
            result = self._run(["goto", url], timeout=90.0)
            self._raise_navigation_error(result)
        return self.snapshot()

    def snapshot(self) -> Snapshot:
        result = self._run(["snapshot"])
        return self._read_snapshot(result)

    def screenshot(self, path: str | Path) -> bool:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        result = self._run(["screenshot", "--filename", str(path)])
        return result.ok

    def act(self, cli_args: list[str]) -> tuple[str, Snapshot]:
        """Run a mapped action, returning (result_text, fresh snapshot)."""
        result = self._run(cli_args)
        if result.snapshot_path or result.snapshot_text:
            snapshot = self._read_snapshot(result)
        else:
            snapshot = self.snapshot()
        return result.result_text(), snapshot

    # -- helpers ------------------------------------------------------------ #

    @staticmethod
    def _raise_navigation_error(result: CliResult) -> None:
        match = _NAVIGATION_ERROR_RE.search(result.stdout)
        if match is None:
            return
        error_text = result.stdout[match.end() :].strip()
        raise BrowserError(f"navigation failed: {error_text}")

    def _read_snapshot(self, result: CliResult) -> Snapshot:
        if not result.snapshot_path and not result.snapshot_text:
            # Explicit capture if the command did not auto-snapshot.
            result = self._run(["snapshot"])
        if result.snapshot_path:
            snapshot_file = (self.cwd / result.snapshot_path).resolve()
            if not snapshot_file.exists():
                raise BrowserError(f"snapshot file missing: {snapshot_file}")
            return parse_snapshot(snapshot_file.read_text(encoding="utf-8"))
        if result.snapshot_text:
            return parse_snapshot(result.snapshot_text)
        raise BrowserError(
            f"no snapshot produced by playwright-cli: {result.stderr or result.stdout}"
        )

    def current_url(self) -> str | None:
        result = self._run(["eval", "() => window.location.href"])
        # playwright-cli prints the eval return value in stdout.
        text = _SNAPSHOT_LINK_RE.sub("", result.stdout).strip()
        for line in text.splitlines():
            line = line.strip().strip("`'\"")
            if line.startswith("http"):
                return line
        return None
