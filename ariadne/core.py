"""The few helpers the CLI needs: errors, output, subprocesses, paths, a lock and
where the flake is. No dependencies beyond the standard library."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .i18n import t  # re-exported: from .core import t

__all__ = ["SCHEMA", "AriadneError", "Config", "Interrupted", "Lock", "Paths", "Result", "emit", "git_dirs",
           "load_config", "lock_path", "paths", "repo_lock", "run", "sha256", "signals_raise", "t"]

FLAKE_ENV = "ARIADNE_FLAKE"
# The graph schema the CLI reads, and the one its own JSON documents carry (SPEC §1.2,
# docs/graph.schema.json). 2: wave 1 (legacy, the Nix spec, roles).
SCHEMA = 2


class AriadneError(Exception):
    """An expected failure: the CLI reports it as {"schema": SCHEMA, "error": {code, message, **fields}}.
    `fields` are extra members of that object (`paths` for graph_stale, say)."""

    def __init__(self, code: str, message: str, **fields):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fields = fields

    def document(self) -> dict:
        return {"code": self.code, "message": self.message, **self.fields}


class Interrupted(BaseException):
    """SIGTERM or SIGHUP arrived while `signals_raise` was active: unwinds like
    KeyboardInterrupt, so `finally` blocks run. The CLI exits 128 + signum."""

    def __init__(self, signum: int):
        super().__init__(signum)
        self.signum = signum


class signals_raise:
    """Within `with`, SIGTERM and SIGHUP raise Interrupted (SIGINT already raises
    KeyboardInterrupt), so cleanup in `finally` runs; the old handlers come back after."""

    SIGNALS = (signal.SIGTERM, signal.SIGHUP)

    def __enter__(self):
        self._old = {}
        try:
            for s in self.SIGNALS:
                self._old[s] = signal.signal(s, self._raise)
        except ValueError:  # not the main thread: signals cannot be caught here
            pass
        return self

    @staticmethod
    def _raise(signum, frame):
        raise Interrupted(signum)

    def __exit__(self, *exc):
        for s, old in self._old.items():
            signal.signal(s, old)


def sha256(data: bytes | None) -> str | None:
    """Hex SHA-256 of a file's bytes; None for a file that does not exist."""
    return None if data is None else hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Paths:
    state_dir: Path
    cache_dir: Path


def _xdg(name: str, default: str) -> Path:
    value = os.environ.get(name)
    return Path(value) if value else Path.home() / default


def paths(create: bool = True) -> Paths:
    p = Paths(state_dir=_xdg("XDG_STATE_HOME", ".local/state") / "ariadne",
              cache_dir=_xdg("XDG_CACHE_HOME", ".cache") / "ariadne")
    if create:
        for d in (p.state_dir, p.cache_dir):
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return p


@dataclass(frozen=True)
class Config:
    repo: Path  # the flake's root: where the spec files are


def _find_flake(start: Path) -> Path | None:
    for d in (start, *start.parents):
        if (d / "flake.nix").is_file():
            return d
    return None


def load_config(flake: str | None = None) -> Config:
    """The flake: `--flake PATH`, else $ARIADNE_FLAKE, else the nearest directory with a
    flake.nix from the current one up. Raises AriadneError flake_not_found."""
    raw = flake or os.environ.get(FLAKE_ENV)
    if raw:
        root = Path(os.path.expanduser(raw)).resolve()
        if not (root / "flake.nix").is_file():
            raise AriadneError("flake_not_found", t("core.flake_not_found", path=str(root)))
        return Config(repo=root)
    root = _find_flake(Path.cwd().resolve())
    if root is None:
        raise AriadneError("flake_not_found", t("core.no_flake_here", env=FLAKE_ENV))
    return Config(repo=root)


@dataclass(frozen=True)
class Result:
    code: int
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.timed_out


def run(argv: list[str], *, cwd=None, timeout: float | None = None) -> Result:
    """Run a program without a shell and capture its output."""
    try:
        cp = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
        return Result(cp.returncode, cp.stdout, cp.stderr)
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return Result(124, out, err, timed_out=True)
    except FileNotFoundError:
        return Result(127, "", f"{argv[0]}: not found")


def emit(obj) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def git_dirs(start: Path) -> tuple[Path, Path] | None:
    """(git dir, common dir) of the checkout that holds `start`, found the way git does
    (a `.git` directory, or a `.git` file `gitdir: …` with an optional `commondir`), with
    no git needed; None outside a checkout. Every worktree of a repository shares the
    common dir."""
    start = Path(start).resolve()
    for d in (start, *start.parents):
        dot = d / ".git"
        if dot.is_dir():
            return dot, dot
        if dot.is_file():
            try:
                line = dot.read_text(encoding="utf-8").strip()
            except OSError:
                return None
            if not line.startswith("gitdir:"):
                return None
            gitdir = (d / line[len("gitdir:"):].strip()).resolve()
            common = gitdir
            try:
                rel = (gitdir / "commondir").read_text(encoding="utf-8").strip()
                common = (gitdir / rel).resolve()
            except OSError:
                pass
            return gitdir, common
    return None


LOCK_NAME = "ariadne.flock"


def lock_path(repo: Path) -> Path:
    """Where the edit lock of a flake lives (SPEC §1.4): `<git common dir>/ariadne.flock`
    in a git checkout (one lock for every worktree of the repository), otherwise
    state_dir/locks/<sha256 of the resolved flake path>.flock."""
    found = git_dirs(repo)
    if found:
        return found[1] / LOCK_NAME
    key = hashlib.sha256(str(Path(repo).resolve()).encode("utf-8")).hexdigest()
    d = paths().state_dir / "locks"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d / f"{key}.flock"


def repo_lock(repo: Path) -> "Lock":
    return Lock(path=lock_path(repo))


class Lock:
    """Blocking advisory lock (flock, exclusive) on state_dir/<name>.lock or on `path`,
    used with `with`."""

    def __init__(self, name: str | None = None, *, path: Path | None = None):
        self.path = path if path is not None else paths().state_dir / f"{name}.lock"
        self._fd = None

    def __enter__(self):
        try:
            self._fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as e:
            raise AriadneError("cannot_lock", t("core.cannot_lock", path=str(self.path), error=e.strerror or str(e)))
        fcntl.flock(self._fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if self._fd is not None:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            os.close(self._fd)
            self._fd = None
