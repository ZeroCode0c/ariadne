"""`ariadne disconnected`: what is in the catalog and in use nowhere, and whether on purpose.

Disconnecting is not deleting (DESIGN §18): a node leaves `use` and its code and catalog
entry stay, so it can come back. The cost of that is that a decision and an oversight look
the same from outside — unless the decision is recorded under [disconnected]. This verb
exists so the question "what is disconnected, and why?" has an answer at all.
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

REPO = load_fixture("graph.json")               # nothing disconnected
LEGACY = load_fixture("graphs/legacy.json")     # desktop-local, undeclared


def ariadne(*argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(["--lang", "en", *argv])
    return code, out.getvalue()


@pytest.fixture
def doc(monkeypatch):
    """Serve a chosen graph document; nothing touches Nix."""
    def use(d):
        monkeypatch.setattr(graph, "load_config", lambda flake=None: Config(repo=Path("/nowhere")))
        monkeypatch.setattr(graph, "load", lambda cfg: copy.deepcopy(d))
    return use


def test_nothing_disconnected_says_so(doc):
    doc(REPO)
    code, out = ariadne("disconnected")
    assert code == 0
    assert "nothing disconnected" in out


def test_lists_an_undeclared_node_and_says_it_is_undeclared(doc):
    doc(LEGACY)
    code, out = ariadne("disconnected")
    assert code == 0
    assert "desktop-local" in out
    assert "legacy" in out          # its kind
    assert "not declared" in out


def test_json_carries_the_rows_as_the_compiler_gave_them(doc):
    doc(LEGACY)
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(["--lang", "en", "disconnected", "--json"])
    assert code == 0
    rows = json.loads(out.getvalue())["disconnected"]
    assert [r["name"] for r in rows] == ["desktop-local"]
    assert rows[0]["declared"] is False and rows[0]["since"] is None


def test_a_declared_node_shows_its_date_its_age_and_its_reason(doc):
    d = copy.deepcopy(LEGACY)
    d["disconnected"][0].update(declared=True, since="2026-12-01", why="replaced by the engine")
    doc(d)
    code, out = ariadne("disconnected")
    assert code == 0
    assert "2026-12-01" in out
    assert "days)" in out                      # the age the CLI computes
    assert "replaced by the engine" in out
    assert "not declared" not in out


def test_a_since_that_is_not_a_date_is_shown_rather_than_hidden(doc):
    d = copy.deepcopy(LEGACY)
    d["disconnected"][0].update(declared=True, since="last winter", why="x")
    doc(d)
    code, out = ariadne("disconnected")
    assert code == 0 and "last winter" in out


def test_an_older_graph_without_the_field_does_not_crash(doc):
    d = copy.deepcopy(LEGACY)
    del d["disconnected"]
    doc(d)
    code, out = ariadne("disconnected")
    assert code == 0 and "nothing disconnected" in out
