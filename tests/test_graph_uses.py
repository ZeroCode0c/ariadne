"""`ariadne uses NAME`: which halves name something — the question `explain` cannot answer.

`explain` says who *gives* a value. Who *consumes* one had no verb, and that is the answer
a decision rests on: before dropping a global override of `python3`, what mattered was which
halves actually used it.
"""

import copy
import io
import json
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from conftest import load_fixture
from ariadne import cli, graph
from ariadne.core import Config

DOC = load_fixture("graph.json")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repo whose primitives' directories hold the halves `uses` reads."""
    root = tmp_path / "repo"
    doc = copy.deepcopy(DOC)
    for p in doc["catalog"]:
        d = root / p["path"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "default.nix").write_text("{ lib }: { name = \"x\"; }\n")
    (root / doc["catalog"][0]["path"] / "nixos.nix").write_text(
        "{ pkgs, ... }: { packages = [ pkgs.ripgrep ]; }  # mentions fd in a comment\n")
    (root / doc["catalog"][1]["path"] / "home.nix").write_text(
        "{ pkgs, ... }: { packages = [ pkgs.ripgrep pkgs.ripgrep-all ]; }\n")
    monkeypatch.setattr(graph, "load_config", lambda flake=None: Config(repo=root))
    monkeypatch.setattr(graph, "load", lambda cfg: doc)
    return root, doc


def ariadne(*argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(["--lang", "en", *argv])
    return code, out.getvalue()


def test_finds_the_halves_that_name_it_and_attributes_them(repo):
    _, doc = repo
    code, out = ariadne("uses", "ripgrep")
    assert code == 0
    assert "nixos.nix" in out and "home.nix" in out
    assert doc["catalog"][0]["name"] in out   # attributed to its primitive, not just listed


def test_a_longer_name_is_not_a_match(repo):
    """`ripgrep` must not match `ripgrep-all`, and `ripgrep-all` only its own file."""
    code, out = ariadne("uses", "ripgrep-all")
    assert code == 0 and "home.nix" in out and "nixos.nix" not in out


def test_a_mention_in_a_comment_does_not_count(repo):
    code, out = ariadne("uses", "fd")
    assert code == 0 and "no half names" in out


def test_nothing_found_says_so(repo):
    code, out = ariadne("uses", "nosuchpackage")
    assert code == 0 and "no half names `nosuchpackage`" in out


def test_json_says_it_is_textual_so_a_reader_does_not_trust_it_blindly(repo):
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(["--lang", "en", "uses", "ripgrep", "--json"])
    doc = json.loads(out.getvalue())
    assert code == 0 and doc["textual"] is True
    assert {r["file"] for r in doc["uses"]} == {
        str(Path(p) / f) for p, f in
        ((DOC["catalog"][0]["path"], "nixos.nix"), (DOC["catalog"][1]["path"], "home.nix"))
    }


def test_the_plain_output_warns_that_it_is_textual(repo):
    code, out = ariadne("uses", "ripgrep")
    assert code == 0 and "textual" in out
