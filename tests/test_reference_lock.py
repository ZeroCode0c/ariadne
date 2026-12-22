"""The reference lock (SPEC §1, "The lock"): a front end that keeps a machine's own
flake.lock outside the repo hands it to Ariadne, and every evaluation reads it."""

import json
import sys
from pathlib import Path

import pytest

from conftest import load_fixture
from ariadne import cli, diff, graph
from ariadne.core import AriadneError, Config

DOC = load_fixture("graph.json")


def recording_nix(tmp_path, monkeypatch):
    """A fake `nix` that records its argv and prints the fixture graph."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "argv.json"
    script = bindir / "nix"
    script.write_text(f"#!{sys.executable}\nimport json, sys\n"
                      f"open({str(log)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
                      f"sys.stdout.write({json.dumps(json.dumps(DOC))})\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    return log


def test_without_a_reference_lock_nix_reads_the_flakes_own(tmp_path, monkeypatch):
    monkeypatch.delenv(graph.LOCK_ENV, raising=False)
    log = recording_nix(tmp_path, monkeypatch)
    graph.load(Config(repo=tmp_path))
    assert "--reference-lock-file" not in json.loads(log.read_text())


def test_the_reference_lock_reaches_nix_eval(tmp_path, monkeypatch):
    lock = tmp_path / "machine.lock"
    lock.write_text("{}")
    monkeypatch.setenv(graph.LOCK_ENV, str(lock))
    log = recording_nix(tmp_path, monkeypatch)
    graph.load(Config(repo=tmp_path))
    argv = json.loads(log.read_text())
    i = argv.index("--reference-lock-file")
    assert argv[i + 1] == str(lock.resolve())
    assert "--no-write-lock-file" in argv


def test_a_missing_reference_lock_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv(graph.LOCK_ENV, str(tmp_path / "nope.lock"))
    with pytest.raises(AriadneError) as e:
        graph.load(Config(repo=tmp_path))
    assert e.value.code == "graph_bad_lock"


def test_the_cli_option_sets_the_reference_lock(tmp_path, monkeypatch):
    monkeypatch.delenv(graph.LOCK_ENV, raising=False)
    lock = tmp_path / "machine.lock"
    lock.write_text("{}")
    seen = {}
    monkeypatch.setattr(cli, "build_parser", _parser_recording(seen))
    try:
        cli.main(["--reference-lock-file", str(lock), "commands"])
    finally:
        __import__("os").environ.pop(graph.LOCK_ENV, None)  # main sets it for the process
    assert seen["env"] == str(lock)


def _parser_recording(seen):
    real = cli.build_parser

    def build():
        parser = real()
        c = parser._subparsers._group_actions[0].choices["commands"]
        c.set_defaults(func=lambda args: seen.update(env=__import__("os").environ.get(graph.LOCK_ENV)) or 0)
        return parser
    return build


def test_the_revision_cache_key_follows_the_reference_lock(tmp_path, monkeypatch):
    a, b = tmp_path / "a.lock", tmp_path / "b.lock"
    a.write_text('{"a": 1}')
    b.write_text('{"b": 2}')
    monkeypatch.setenv(graph.LOCK_ENV, str(a))
    key_a = diff._lock_key(tmp_path, "HEAD")
    monkeypatch.setenv(graph.LOCK_ENV, str(b))
    key_b = diff._lock_key(tmp_path, "HEAD")
    assert key_a != key_b and key_a.startswith("ref") and key_b.startswith("ref")
