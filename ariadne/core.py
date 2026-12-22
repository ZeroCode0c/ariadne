"""The few helpers the CLI needs: errors, output, subprocesses, paths, a lock and
where the flake is. No dependencies beyond the standard library."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .i18n import t  # re-exported: from .core import t

__all__ = ["SCHEMA", "AriadneError", "Config", "Lock", "Paths", "Result", "emit", "load_config", "paths", "run", "t"]

FLAKE_ENV = "ARIADNE_FLAKE"
# The graph schema the CLI reads, and the one its own JSON documents carry (SPEC §1.2,
# docs/graph.schema.json). 2: wave 1 (legacy, the Nix spec, roles).
SCHEMA = 2


class AriadneError(Exception):
    """An expected failure: the CLI reports it as {"schema": SCHEMA, "error": {code, message}}."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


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


class Lock:
    """Blocking advisory lock on state_dir/<name>.lock, used with `with`."""

    def __init__(self, name: str):
        self.path = paths().state_dir / f"{name}.lock"
        self._fd = None

    def __enter__(self):
        self._fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(self._fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if self._fd is not None:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            os.close(self._fd)
            self._fd = None
