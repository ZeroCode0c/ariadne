"""Maps merged key by key (`merge = "keys"`, SPEC §2.2, DESIGN §5): every layer adds
its keys and, for each key, the nearest layer that gives it decides.

- The graph (tests/fixtures/graphs/keys.json, from nix/compiler/tests/repo-keys): each
  layer's `keys`, each deviation's `key`; `explain` key by key, text and JSON; the host
  view.
- `spec` with the Nix spec giving part of a `keys` map: only Nix's keys are Nix's.
- The scope warning's alternative for a `keys` map: one `set P.S.KEY` per key that
  changes, none when a key goes away.
- With nix, a throwaway flake whose primitive has an `attrsOf str` slot merged by keys:
  a per-key `spec set` adds to the default instead of replacing it.
"""

import copy
import json
import shutil

import pytest

from conftest import ROOT, load_fixture
from ariadne import graph, ops, scope
from test_graph_cli import DOC, as_json, ariadne, repo  # noqa: F401  (repo is a fixture)
from test_map_slots import with_map
from test_ops_git import git, write

KEYS = load_fixture("graphs/keys.json")


@pytest.fixture
def keys_doc(monkeypatch):
    doc = copy.deepcopy(KEYS)
    monkeypatch.setattr(graph, "load_config", lambda flake=None: None)
    monkeypatch.setattr(graph, "load", lambda cfg: copy.deepcopy(doc))
    return doc


# --- explain, key by key -------------------------------------------------------------

def test_explain_says_which_layer_decides_each_key(keys_doc):
    code, out = ariadne("explain", "desktop", "palette.apps")
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == ('palette.apps for alice on desktop = '
                        '{"editor": "warm", "panel": "plain", "terminal": "night", "viewer": "soft"}')
    assert lines[1] == "  scope user, attribute set of string, merge keys"
    body = [line.rstrip() for line in lines[2:-1]]
    assert body == [
        '  editor = "warm"',
        '    ✓ 1  "warm"                set look (attached in hosts/desktop/host.toml)',
        '  panel = "plain"',
        '    ✓ 0  "plain"               default',
        '  terminal = "night"',
        '    · 1  "warm"                set look (attached in hosts/desktop/host.toml)',
        '    · 2  "dark"                users/alice/user.toml',
        '    ✓ 3  "night"               users/alice/on/desktop.toml',
        '  viewer = "soft"',
        '    ✓ 2  "soft"                users.alice.palette.apps in the Nix spec (spec.nix:3)',
    ]
    assert lines[-1].startswith("  Maps are joined key by key")


def test_explain_a_host_map_and_in_spanish(keys_doc):
    _, out = ariadne("explain", "desktop", "ports.open")
    assert "  db = 6000\n    · 1  5432" in out and "    ✓ 2  6000                  hosts/desktop/host.toml" in out
    code, out = ariadne("--lang", "es", "explain", "laptop", "palette.apps")
    assert code == 0 and '  terminal = "dark"' in out and "clave a clave" in out


def test_explain_json_carries_each_layers_keys(keys_doc):
    code, doc = as_json("explain", "laptop", "palette.apps")
    assert code == 0 and doc["merge"] == "keys" and doc["user"] == "alice"
    assert doc["value"] == {"editor": "warm", "panel": "plain", "terminal": "dark", "viewer": "soft"}
    by_key = {k: layer["source"]["kind"] for layer in doc["layers"] for k in layer["keys"]}
    assert by_key == {"panel": "default", "editor": "set", "viewer": "nix", "terminal": "file"}
    assert all(layer["wins"] == bool(layer["keys"]) for layer in doc["layers"])


def test_explain_lists_the_layers_that_give_no_key(keys_doc):
    apps = keys_doc["hosts"]["desktop"]["user_values"]["alice"]["values"]["palette"]["apps"]
    apps["layers"].append({"level": 3, "value": {}, "wins": False, "keys": [], "source": {"kind": "file", "path": "x.toml"}})
    _, out = ariadne("explain", "desktop", "palette.apps")
    assert "  (gives no key)\n    · 3  {}                    x.toml\n" in out


def test_the_host_view_counts_the_deciding_layers_and_names_the_key_of_a_deviation(keys_doc):
    _, out = ariadne("graph", "desktop")
    assert "own value: ports.open.db = 6000 (set net says 5432, in hosts/desktop/host.toml)" in out
    assert 'own value: palette.apps.terminal = "night" (set look says "warm", in users/alice/on/desktop.toml)' in out
    assert '    alice: apps = {"editor": "warm", "panel": "plain", "terminal": "night", "viewer": "soft"}    ← key by key, from 4 layers' in out
    assert '    open = {"cache": 6379, "db": 6000, "web": 80}    ← key by key, from 3 layers' in out


# --- spec: what the Nix spec gives of a `keys` map ------------------------------------

def keys_map(doc, nix_keys):
    doc = with_map(doc)
    tui = next(p for p in doc["catalog"] if p["name"] == "tui")
    tui["slots"]["apps"]["merge"] = "keys"
    doc["nix_spec"] = {"users/alice/user.toml": {"attr": "users.alice", "path": "spec.nix", "line": 1, "use": [],
                                                 "off": [], "values": {"tui": {"apps": nix_keys}}}}
    return doc


@pytest.mark.parametrize("argv, refused", [
    (["set", "user:alice", "tui.apps.foot", "y"], False),  # a key Nix does not give joins its map
    (["set", "user:alice", "tui.apps.kitty", "y"], True),  # Nix's key
    (["unset", "user:alice", "tui.apps.kitty"], True),  # only Nix gives it
    (["set", "user:alice", "tui.apps", '{ foot = "y" }'], False),  # a whole map sharing no key
    (["set", "user:alice", "tui.apps", '{ kitty = "y", foot = "y" }'], True),
])
def test_only_the_keys_nix_gives_are_refused(repo, monkeypatch, argv, refused):  # noqa: F811
    doc = keys_map(DOC, {"kitty": "x"})
    monkeypatch.setattr(graph, "load", lambda cfg: copy.deepcopy(doc))
    code, out = as_json("spec", *argv, "--yes")
    if refused:
        assert code == 2 and out["error"]["code"] == "graph_from_nix", out
    else:
        assert code == 0 and out["written"], out


def test_a_single_map_from_nix_is_still_refused_whole(repo, monkeypatch):  # noqa: F811
    doc = keys_map(DOC, {"kitty": "x"})
    next(p for p in doc["catalog"] if p["name"] == "tui")["slots"]["apps"]["merge"] = "single"
    monkeypatch.setattr(graph, "load", lambda cfg: copy.deepcopy(doc))
    assert as_json("spec", "set", "user:alice", "tui.apps.foot", "y")[1]["error"]["code"] == "graph_from_nix"


# --- the scope warning's alternative ---------------------------------------------------

@pytest.mark.parametrize("before, after, want", [
    ({"a": "1", "b": "2"}, {"a": "1", "b": "3"}, [["tui.apps.b", '"3"']]),
    ({"a": "1"}, {"a": "9", "c": "4"}, [["tui.apps.a", '"9"'], ["tui.apps.c", '"4"']]),
    ({"a": "1"}, {"a": "1"}, []),
    (None, {"x y": "1"}, [["tui.apps", '{ "x y" = "1" }']]),  # not a bare key: the whole map
    ({"a": "1", "b": "2"}, {"a": "1"}, None),  # a key goes away: nothing nearer removes it
])
def test_key_sets(before, after, want):
    got = scope._key_sets("user:alice@laptop", "tui.apps", before, after)
    assert (None if got is None else [o["args"] for o in got]) == want


def test_the_scope_alternative_of_a_keys_map_sets_only_the_changed_keys():
    before = with_map(DOC)
    next(p for p in before["catalog"] if p["name"] == "tui")["slots"]["apps"]["merge"] = "keys"
    after = copy.deepcopy(before)
    after["hosts"]["laptop"]["user_values"]["alice"]["values"]["tui"] = {
        "apps": {"value": {"kitty": "base", "foot": "warm"}, "defined": True, "layers": []}}
    wide = {"op": "unset", "target": "set:studio", "args": ["tui.apps.kitty"]}
    changed = {"user:alice@laptop": {"values": [{"slot": "tui.apps", "from": {"kitty": "x", "foot": "warm"},
                                                 "to": {"kitty": "base", "foot": "warm"}}]}}
    got, reason = scope._propose(before, after, wide, "user:alice@laptop", ["user:alice@laptop"], changed)
    assert reason is None and got == [{"op": "set", "target": "user:alice@laptop", "args": ["tui.apps.kitty", '"base"']}]
    gone = {"user:alice@laptop": {"values": [{"slot": "tui.apps", "from": {"kitty": "x", "foot": "warm"}, "to": {"foot": "warm"}}]}}
    assert scope._propose(before, after, wide, "user:alice@laptop", ["user:alice@laptop"], gone) == (None, "keys")


# --- with nix: a throwaway flake --------------------------------------------------------

FLAKE = '''{
  inputs.ariadne.url = "path:ROOT";
  outputs = { ariadne, ... }:
    let c = ariadne.lib.compiler { lib = ariadne.inputs.nixpkgs.lib; root = ./.; namespace = "t"; language = "en";
                                   primitives = [ ./modules/palette ]; };
    in { ariadne.graph = c.graph [ "desktop" ]; };
}
'''
PALETTE = '''{ lib }:
{
  name = "palette";
  kind = "setting";
  description = "A colour scheme per application, merged key by key.";
  slots.apps = { scope = "user"; type = lib.types.attrsOf lib.types.str; default = { panel = "plain"; };
                 merge = "keys"; description = "Scheme per application."; };
}
'''


@pytest.mark.skipif(shutil.which("nix") is None or shutil.which("git") is None, reason="needs nix and git")
def test_a_key_set_by_spec_adds_to_the_default_against_the_compiler(tmp_path, monkeypatch):
    import tempfile
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(tmp))
    monkeypatch.setattr(tempfile, "tempdir", None)
    root = tmp_path / "flake"
    write(root, "flake.nix", FLAKE.replace("ROOT", str(ROOT)))
    write(root, "modules/palette/default.nix", PALETTE)
    write(root, "modules/palette/home.nix", "{ ... }: { }\n")
    write(root, "hosts/desktop/host.toml", 'users = ["alice"]\nuse = ["look"]\n')
    write(root, "sets/look.toml", 'use = ["palette"]\n\n[palette.apps]\neditor = "warm"\nterminal = "warm"\n')
    write(root, "users/alice/user.toml", "# alice\n")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "start")

    def run(*argv):
        code, out = ariadne("--flake", str(root), *argv, "--json")
        return code, json.loads(out)

    code, doc = run("graph", "desktop", "palette")
    assert code == 0 and doc["primitive"]["slots"]["apps"]["merge"] == "keys", doc
    code, doc = run("spec", "set", "user:alice", "palette.apps.terminal", "dark", "--yes")
    assert code == 0 and doc["written"], doc
    code, doc = run("explain", "desktop", "palette.apps")
    # The default's key and the set's other key stay: the user's key adds to them.
    assert doc["value"] == {"panel": "plain", "editor": "warm", "terminal": "dark"}
    assert {k: x["source"].get("path") for x in doc["layers"] for k in x["keys"]} == {
        "panel": None, "editor": "sets/look.toml", "terminal": "users/alice/user.toml"}
    code, doc = run("spec", "set", "user:alice@desktop", "palette.apps.terminal", "night", "--yes")
    assert code == 0 and doc["written"], doc
    code, doc = run("graph", "desktop")
    alice = doc["user_values"]["alice"]
    assert alice["values"]["palette"]["apps"]["value"] == {"panel": "plain", "editor": "warm", "terminal": "night"}
    assert [(d["key"], d["value"], d["set_value"], d["file"]) for d in alice["deviations"]] == [
        ("terminal", "night", "warm", "users/alice/on/desktop.toml")]
    # Removing the user's keys brings the set's value back; nothing is lost on the way.
    run("spec", "unset", "user:alice@desktop", "palette.apps.terminal", "--yes")
    run("spec", "unset", "user:alice", "palette.apps.terminal", "--yes")
    code, doc = run("explain", "desktop", "palette.apps")
    assert doc["value"] == {"panel": "plain", "editor": "warm", "terminal": "warm"}
    assert (root / "users/alice/user.toml").read_text() == "# alice\n"
    code, doc = run("ops", "infer")
    assert doc["ops"] == []


def test_ops_on_a_keys_map_commute_per_key_as_on_any_map():
    a = ops.canonical("set", "user:alice", ["palette.apps.kitty", '"x"'])
    b = ops.canonical("set", "user:alice@desktop", ["palette.apps.kitty", '"y"'])
    c = ops.canonical("set", "user:alice", ["palette.apps.foot", '"z"'])
    assert ops.commutes(a, b) == "independent" and ops.commutes(a, c) == "independent"
