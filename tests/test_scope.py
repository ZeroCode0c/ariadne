"""The scope warning `graph_wide_effect` (ariadne/scope.py, SPEC §1.4 "Scope of an edit").

Three kinds of check:
- the heuristic (ariadne/scope_heuristic.py), which only proposes cuts, reproduces the
  compiler's reachability: against the fixture graphs and, with nix, against the
  compiler on edited copies of its fixture repos;
- the orchestration with a fake evaluator (no nix): `affects` is what the evaluated
  graph says, alternatives are kept only when their own evaluation confirms them, the
  number of evaluations;
- with nix and git, end to end: `spec` and `spec batch` on a throwaway flake made of
  the compiler's fixture repo, and every alternative they offer applied for real.
"""

import copy
import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import ROOT, load_fixture

from ariadne import graph, i18n, scope, scope_heuristic
from ariadne.core import AriadneError, Config
from test_graph_cli import ariadne

FIXTURE_DOCS = ["graph.json", "graphs/roles.json", "graphs/legacy.json"]
DOC = load_fixture("graph.json")
REPO = ROOT / "nix" / "compiler" / "tests" / "repo"
OFF_TUI = {"op": "off", "target": "set:studio", "args": ["tui"]}
needs_nix = pytest.mark.skipif(shutil.which("nix") is None or shutil.which("git") is None, reason="needs nix and git")


# --- the heuristic against the compiler ----------------------------------------------

@pytest.mark.parametrize("name", FIXTURE_DOCS)
def test_the_heuristic_reproduces_the_fixture_trees(name):
    doc = load_fixture(name)
    w = scope_heuristic.world(doc)
    for h, hv in doc["hosts"].items():
        tr = scope_heuristic.trees(w, h)
        assert tr["host"] == {n["name"] for n in hv["tree"]}, h
        assert tr["on"] == set(hv["active"]), h
        for u, uv in hv["user_values"].items():
            reached, on = tr["users"][u]
            assert reached == {n["name"] for n in uv["tree"]}, (h, u)
            assert on == set(uv["active"]), (h, u)


def build(prims, sets, hosts):
    """A document with only what the heuristic reads (no values). prims: {name: {"halves",
    "owns": {name: halves}}}; sets: {S: {"use", "off"}}; hosts: {H: {"use", "off",
    "users": {U: {"use", "off", "use_here", "off_here"}}}}."""
    catalog = [{"name": p, "kind": "program", "halves": x["halves"], "slots": {},
                "owns": [{"name": f"{p}/{o}", "kind": "fragment", "halves": h} for o, h in x.get("owns", {}).items()]}
               for p, x in prims.items()]
    return {"catalog": catalog,
            "sets": {s: {"use": v.get("use", []), "off": v.get("off", []), "roles": {}} for s, v in sets.items()},
            "hosts": {h: {"use": v.get("use", []), "off": v.get("off", []), "roles": [],
                          "user_values": {u: {"use_by_file": {"user": x.get("use", []), "user@host": x.get("use_here", [])},
                                              "off_by_file": {"user": x.get("off", []), "user@host": x.get("off_here", [])}}
                                          for u, x in v.get("users", {}).items()}}
                      for h, v in hosts.items()}}


def test_a_cut_that_would_reach_further_is_not_proposed():
    # inner brings tool and its fragment; via `wide` the host cuts the fragment, via
    # `outer` it does not. Detaching inner from outer leaves tool on (through wide) but
    # without its fragment; cutting inner in the host file would switch tool off too.
    prims = {"tool": {"halves": ["user"], "owns": {"f": ["user"]}}}
    sets = {"inner": {"use": ["tool"]}, "outer": {"use": ["inner"]}, "wide": {"use": ["inner"], "off": ["tool/f"]}}
    doc = build(prims, sets, {h: {"use": ["outer", "wide"], "users": {"ann": {}}} for h in ("a", "b")})
    wide = {"op": "detach", "target": "set:outer", "args": ["inner"]}
    cut = {"op": "off", "target": "host:a", "args": ["inner"]}
    assert scope_heuristic.cut_matches(doc, wide, cut, ["host:a", "user:ann@a"]) is False
    cut = {"op": "off", "target": "host:a", "args": ["tool/f"]}
    assert scope_heuristic.cut_matches(doc, wide, cut, ["host:a", "user:ann@a"]) is True


def test_the_heuristic_says_when_it_cannot_tell():
    assert scope_heuristic.cut_matches(DOC, {"op": "unset", "target": "set:studio", "args": ["engine.extra"]},
                                       {"op": "off", "target": "host:desktop", "args": ["tui"]}, []) is None


EDITS = {  # repo: tests/fixtures/graph.json's repository
    "repo": [
        ({"op": "off", "target": "set:studio", "args": ["tui"]}, "sets/studio.toml", "off", ["tui"]),
        ({"op": "off", "target": "set:base", "args": ["tui/aliases"]}, "sets/base.toml", "off", ["tui/aliases"]),
        ({"op": "detach", "target": "set:studio", "args": ["engine"]}, "sets/studio.toml", "use", ["base"]),
        ({"op": "detach", "target": "user:alice", "args": ["studio"]}, "users/alice/user.toml", "use", []),
        ({"op": "off", "target": "user:alice", "args": ["tui"]}, "users/alice/user.toml", "off", ["tui"]),
    ],
    "repo-roles": [
        ({"op": "detach", "target": "set:watch", "args": ["viewer"]}, "sets/watch.toml", "use", []),
        ({"op": "off", "target": "set:watch", "args": ["beacon"]}, "sets/watch.toml", "off", ["beacon"]),
    ],
}


def _edit_file(path, key, value):
    from ariadne import tomledit
    table, _, k = key.rpartition(".")
    text = path.read_text(encoding="utf-8")
    path.write_text(tomledit.edit(text, table or None, k, value, remove=value is None), encoding="utf-8")


def _active(doc):
    return {**{f"host:{h}": frozenset(v["active"]) for h, v in doc["hosts"].items()},
            **{f"user:{u}@{h}": frozenset(x["active"]) for h, v in doc["hosts"].items()
               for u, x in v["user_values"].items()}}


@pytest.mark.skipif(shutil.which("nix") is None, reason="needs nix")
def test_the_heuristic_predicts_what_the_compiler_switches_on(tmp_path):
    """Each edit made for real on a copy of a fixture repo and compiled: every
    destination's `on` nodes are what the heuristic said."""
    tests = ROOT / "nix" / "compiler" / "tests"
    setups = {
        "repo": ("[ {d}/modules/engine {d}/modules/tui ]".format(d=tests / "repo"), "null", '[ "desktop" "laptop" ]',
                 "graph.json"),
        "repo-roles": ("[ {d}/modules/beacon {d}/modules/viewer ]".format(d=tests / "repo-roles"),
                       "ROOT/spec.nix", '[ "desktop" "laptop" "media-box" "nas" "tv" ]', "graphs/roles.json"),
    }
    cases, exprs = [], []
    for repo, edits in EDITS.items():
        prims, spec, hosts, fixture = setups[repo]
        for i, (op, file, key, value) in enumerate(edits):
            root = tmp_path / f"{repo}-{i}"
            shutil.copytree(tests / repo, root)
            _edit_file(root / file, key, value)
            spec_arg = spec.replace("ROOT", str(root))
            exprs.append(f'((import {ROOT}/nix/compiler {{ inherit lib; language = "en"; namespace = "t"; '
                         f'root = {root}; primitives = {prims}; spec = {spec_arg}; }}).graph {hosts})')
            cases.append((fixture, op))
    expr = f'let lib = (builtins.getFlake "{ROOT}").inputs.nixpkgs.lib; in [ {" ".join(exprs)} ]'
    out = subprocess.run(["nix", "eval", "--json", "--impure", "--expr", expr],
                         capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr[-2000:]
    for (fixture, op), new in zip(cases, json.loads(out.stdout)):
        assert _active(new) == scope_heuristic.simulate(load_fixture(fixture), [op]), op


# --- the orchestration, with a fake evaluator ----------------------------------------

def drop(doc, dest, node):
    """`doc` with `node` off in one result (host:H or user:U@H)."""
    host = scope._host_of(dest)
    view = doc["hosts"][host] if dest.startswith("host:") else doc["hosts"][host]["user_values"][dest[5:].split("@")[0]]
    view["active"] = [n for n in view["active"] if n != node]
    return doc


# Which results an `off = ["tui"]` in each file reaches, in the fixture repo.
REACHES = {"sets/studio.toml": ["host:desktop", "user:alice@desktop", "user:alice@laptop"],
           "hosts/desktop/host.toml": ["host:desktop", "user:alice@desktop"],
           "hosts/laptop/host.toml": ["user:alice@laptop"],
           "users/alice/on/laptop.toml": ["user:alice@laptop"],
           "users/alice/on/desktop.toml": ["user:alice@desktop"]}


class FakeEv:
    """The fixture repo's files, and a stand-in for the compiler: `off = [… "tui" …]` in
    a file switches tui off where REACHES says (plus what `extra` adds)."""

    def __init__(self, extra=None, fail=(), touch_sets=()):
        self.extra = extra or {}
        self.fail = fail
        self.touch_sets = touch_sets  # files whose edit also changes a set (a top-level move)
        self.calls = []

    def read(self, path):
        f = REPO / path
        return f.read_text() if f.exists() else None

    def evaluate(self, texts):
        self.calls.append(sorted(texts))
        if any(p in self.fail for p in texts):
            return None
        doc = copy.deepcopy(DOC)
        for path, text in texts.items():
            if '"tui"' in "".join(line for line in (text or "").splitlines() if line.startswith("off =")):
                for dest in REACHES[path] + self.extra.get(path, []):
                    drop(doc, dest, "tui")
            if path in self.touch_sets:
                doc["sets"]["old"]["off"] = doc["sets"]["old"]["off"] + ["tui"]
        return doc


def test_affects_and_the_alternatives_come_from_evaluations():
    ev = FakeEv()
    w = scope.wide_effect(DOC, OFF_TUI, ev)
    # alice on desktop gets studio from the host: she counts under host:desktop
    assert w["affects"] == ["host:desktop", "user:alice@laptop"]
    assert w["alternative"] == [{"op": "off", "target": "host:desktop", "args": ["tui"]},
                                {"op": "off", "target": "user:alice@laptop", "args": ["tui"]}]
    assert w["unmatched"] == []
    # the edit, then both alternatives in one round (they are on different machines)
    assert ev.calls == [["sets/studio.toml"], ["hosts/desktop/host.toml", "users/alice/on/laptop.toml"]]


def test_here_verifies_only_what_is_for_here():
    ev = FakeEv()
    w = scope.wide_effect(DOC, OFF_TUI, ev, here="user:alice@laptop")
    assert w["affects"] == ["host:desktop", "user:alice@laptop"] and w["here"] == "user:alice@laptop"
    assert w["alternative"] == [{"op": "off", "target": "user:alice@laptop", "args": ["tui"]}]
    assert ev.calls == [["sets/studio.toml"], ["users/alice/on/laptop.toml"]]
    # the host is the machine: its user's own edit is "here" too
    assert scope.wide_effect(DOC, OFF_TUI, FakeEv(), here="host:laptop")["alternative"] == w["alternative"]


def test_a_graph_already_evaluated_saves_the_edits_evaluation():
    ev = FakeEv()
    after = FakeEv().evaluate({"sets/studio.toml": 'off = ["tui"]\n'})
    assert scope.wide_effect(DOC, OFF_TUI, ev, after=after)["affects"] == ["host:desktop", "user:alice@laptop"]
    assert len(ev.calls) == 1  # only the round of alternatives


def test_an_alternative_the_compiler_does_not_confirm_is_dropped():
    # In this fake world the cut in desktop's host file also changes alice on laptop:
    # it is not offered.
    ev = FakeEv(extra={"hosts/desktop/host.toml": ["user:alice@laptop"]})
    w = scope.wide_effect(DOC, OFF_TUI, ev, here="host:desktop")
    assert w["alternative"] == [] and w["unmatched"] == [{"target": "host:desktop", "reason": "unverified"}]
    assert len(ev.calls) == 2


def test_a_round_that_cannot_be_told_apart_is_evaluated_one_by_one():
    # The cut in desktop's host file also moves something at the top level (a set): in
    # one round nobody can say whose change that is, so each is evaluated alone, and
    # only the one that changes nothing else is offered.
    ev = FakeEv(touch_sets=("hosts/desktop/host.toml",))
    w = scope.wide_effect(DOC, OFF_TUI, ev)
    assert w["alternative"] == [{"op": "off", "target": "user:alice@laptop", "args": ["tui"]}]
    assert w["unmatched"] == [{"target": "host:desktop", "reason": "unverified"}]
    assert len(ev.calls) == 4  # the edit, the round, then each alternative alone


def test_an_alternative_that_does_not_evaluate_is_dropped():
    w = scope.wide_effect(DOC, OFF_TUI, FakeEv(fail=("users/alice/on/laptop.toml",)))
    assert w["alternative"] == [{"op": "off", "target": "host:desktop", "args": ["tui"]}]
    assert w["unmatched"] == [{"target": "user:alice@laptop", "reason": "unverified"}]


def test_no_warning_when_the_edit_does_not_evaluate_or_reaches_one_destination():
    assert scope.wide_effect(DOC, OFF_TUI, FakeEv(fail=("sets/studio.toml",))) is None
    # desktop cuts tui/aliases already: only alice on laptop changes
    ev = FakeEv()
    ev.evaluate = lambda texts: drop(copy.deepcopy(DOC), "user:alice@laptop", "tui/aliases")
    assert scope.wide_effect(DOC, {"op": "off", "target": "set:base", "args": ["tui/aliases"]}, ev) is None


def _values_without(texts):
    doc = copy.deepcopy(DOC)
    for h in doc["hosts"].values():
        for view in [h, *h["user_values"].values()]:
            for prim, slots in view["values"].items():
                for name, slot in slots.items():
                    if (prim, name) == ("engine", "extra"):
                        slots[name] = dict(slot, value=[])
    return doc


def test_a_union_value_has_no_narrow_alternative_and_costs_no_round():
    ev = FakeEv()
    ev.evaluate = lambda texts: ev.calls.append(sorted(texts)) or _values_without(texts)
    w = scope.wide_effect(DOC, {"op": "unset", "target": "set:studio", "args": ["engine.extra"]}, ev)
    assert len(ev.calls) == 1
    if w is not None:  # how many destinations show engine.extra is the fixture's
        assert w["alternative"] == [] and {x["reason"] for x in w["unmatched"]} == {"union"}


def test_proposals_on_one_machine_are_in_different_rounds_and_role_holders_alone():
    before = {"hosts": {"a": {"roles": []}, "b": {"roles": []}, "c": {"roles": [{"set": "s", "role": "r"}]}}}
    props = [{"for": d} for d in ("host:a", "user:u@a", "host:b", "host:c", "user:u@b")]
    rounds = [[p["for"] for p in r] for r in scope._rounds(props, before)]
    assert rounds == [["host:a", "host:b"], ["user:u@a", "user:u@b"], ["host:c"]]


def test_a_host_whose_only_change_is_an_error_goes_with_its_users():
    def entry(h, u, **kw):
        return {"host": h, "user": u, "on": [], "off": [], "values": [], "roles": {"gained": [], "lost": []},
                "errors": {"new": [], "fixed": []}, "warnings": {"new": [], "fixed": []}, "legacy_debt": None, **kw}
    changes = {"host:laptop": entry("laptop", None, errors={"new": [], "fixed": [{"code": "scope"}]}),
               "user:alice@laptop": entry("laptop", "alice", off=[{"node": "engine"}]),
               "host:desktop": entry("desktop", None, errors={"new": [{"code": "x"}], "fixed": []})}
    got = scope._destinations(changes, None, DOC)
    assert got == {"user:alice@laptop": ["host:laptop", "user:alice@laptop"], "host:desktop": ["host:desktop"]}


@pytest.mark.parametrize("op, target, yes", [
    ("off", "set:s", True), ("detach", "set:s", True), ("unset", "set:s", True), ("remove", "set:s", True),
    ("off", "user:u", True), ("detach", "user:u", True), ("unset", "user:u", True), ("remove", "user:u", True),
    ("attach", "set:s", False), ("set", "set:s", False), ("add", "set:s", False), ("on", "set:s", False),
    ("off", "host:h", False), ("off", "user:u@h", False), ("detach", "host:h", False),
])
def test_only_narrowing_ops_on_shared_files_are_looked_at(op, target, yes):
    assert scope.narrowing(op, target) is yes
    if not yes:
        ev = FakeEv()
        assert scope.wide_effect(DOC, {"op": op, "target": target, "args": ["x"]}, ev) is None and ev.calls == []


@pytest.mark.parametrize("raw, ok", [("host:desktop", True), ("user:alice@laptop", True), ("user:alice", False),
                                     ("set:studio", False), ("desktop", False), ("host:", False)])
def test_here_is_a_destination(raw, ok):
    if ok:
        assert scope.check_here(raw) == raw
    else:
        with pytest.raises(AriadneError) as e:
            scope.check_here(raw)
        assert e.value.code == "graph_bad_here"


@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_message_names_what_it_changes(lang):
    i18n.set_lang(lang)
    w = scope.wide_effect(DOC, OFF_TUI, FakeEv(), here="host:laptop")
    text = scope.message(w)
    assert "host:desktop, user:alice@laptop" in text and "off user:alice@laptop tui" in text and "{" not in text
    for reason in ("union", "unpredictable", "not_equal", "user_scope", "unverified"):
        line = scope.message(dict(w, alternative=[], unmatched=[{"target": "host:x", "reason": reason}]))
        assert "host:x" in line and "{" not in line, reason


def test_the_warning_is_plain_json():
    w = scope.wide_effect(DOC, OFF_TUI, FakeEv())
    assert json.loads(json.dumps(w)) == w
    assert scope.owners(DOC, "set:studio") == []  # #9: no owner field yet


# --- end to end, with the compiler ---------------------------------------------------

def git(root, *argv):
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *argv],
                          capture_output=True, text=True, check=True).stdout


FLAKE = '''{
  inputs.ariadne.url = "path:ROOT";
  outputs = { ariadne, ... }:
    let c = ariadne.lib.compiler { lib = ariadne.inputs.nixpkgs.lib; root = ./.; namespace = "t"; language = "en";
                                   primitives = [ ./modules/engine ./modules/tui ]; spec = null; };
    in { ariadne.graph = c.graph [ "desktop" "laptop" ]; };
}
'''


@pytest.fixture
def flake(tmp_path, monkeypatch):
    """The compiler's fixture repo as a flake in a git repository of its own."""
    import tempfile
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(tmp))
    monkeypatch.setattr(tempfile, "tempdir", None)
    root = tmp_path / "flake"
    shutil.copytree(REPO, root)
    (root / "flake.nix").write_text(FLAKE.replace("ROOT", str(ROOT)))
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "start")
    yield root
    assert git(root, "worktree", "list", "--porcelain").count("worktree ") == 1  # scratch checkouts are gone
    assert list(tmp.iterdir()) == []


def run(flake, *argv, stdin=None, monkeypatch=None):
    if stdin is not None:
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(stdin)))
    code, out = ariadne("--flake", str(flake), *argv)
    return code, (json.loads(out) if "--json" in argv else out)


def counting(monkeypatch, flake):
    """Count the graph's evaluations: in the flake itself, and in scratch checkouts."""
    seen = {"main": 0, "scratch": 0}
    real = graph.load

    def load(cfg):
        seen["main" if Path(cfg.repo) == flake else "scratch"] += 1
        return real(cfg)
    monkeypatch.setattr(graph, "load", load)
    return seen


@needs_nix
def test_spec_warns_with_alternatives_the_compiler_confirmed(flake, monkeypatch):
    seen = counting(monkeypatch, flake)
    before = (flake / "sets/studio.toml").read_text()
    code, doc = run(flake, "spec", "off", "set:studio", "tui", "--json")
    assert code == 0 and doc["written"] is False
    [w] = doc["warnings"]
    assert w["code"] == "graph_wide_effect" and w["affects"] == ["host:desktop", "user:alice@laptop"]
    assert w["alternative"] == [{"op": "off", "target": "host:desktop", "args": ["tui"]},
                                {"op": "off", "target": "user:alice@laptop", "args": ["tui"]}]
    assert w["message"] == scope.message(w)
    assert (flake / "sets/studio.toml").read_text() == before
    assert seen == {"main": 1, "scratch": 2}  # before; the edit and one round of alternatives
    code, text = run(flake, "spec", "off", "set:studio", "tui")
    assert "warning: off on set:studio (tui) changes 2 destinations" in text


@needs_nix
def test_spec_yes_still_writes_and_its_check_is_the_edits_evaluation(flake, monkeypatch):
    seen = counting(monkeypatch, flake)
    code, doc = run(flake, "spec", "off", "set:studio", "tui", "--here", "user:alice@laptop", "--yes", "--json")
    assert code == 0 and doc["written"] is True
    assert 'off = ["tui"]' in (flake / "sets/studio.toml").read_text()
    [w] = doc["warnings"]
    assert w["here"] == "user:alice@laptop"
    assert w["alternative"] == [{"op": "off", "target": "user:alice@laptop", "args": ["tui"]}]
    assert seen == {"main": 2, "scratch": 1}  # before and the check; one round, for here
    code, doc = run(flake, "spec", "off", "set:studio", "tui", "--here", "set:studio", "--json")
    assert code == 2 and doc["error"]["code"] == "graph_bad_here"


@needs_nix
def test_the_state_includes_uncommitted_changes(flake, monkeypatch):
    # alice already cuts tui on laptop, not committed (a new file Git was told about)
    (flake / "users/alice/on").mkdir(parents=True)
    (flake / "users/alice/on/laptop.toml").write_text('off = ["tui"]\n')
    git(flake, "add", "--intent-to-add", "users/alice/on/laptop.toml")
    code, doc = run(flake, "spec", "off", "set:studio", "tui", "--json")
    assert code == 0 and doc["warnings"] == []  # only desktop changes now
    # checked on HEAD instead, laptop changes too
    code, doc = run(flake, "spec", "off", "set:studio", "tui", "--base", "HEAD", "--json")
    assert code == 0 and doc["warnings"][0]["affects"] == ["host:desktop", "user:alice@laptop"]


@needs_nix
def test_a_batch_warns_per_edit_with_its_index_and_here(flake, monkeypatch):
    edits = [{"op": "attach", "target": "host:laptop", "args": ["tui"]},
             {"op": "off", "target": "set:studio", "args": ["tui"], "here": "host:desktop"},
             {"op": "unset", "target": "set:studio", "args": ["engine.extra"]}]
    code, doc = run(flake, "spec", "batch", "--json", stdin=edits, monkeypatch=monkeypatch)
    assert code == 0, doc
    by_index = {w["index"]: w for w in doc["warnings"]}
    assert set(by_index) <= {1, 2} and 1 in by_index
    assert by_index[1]["alternative"] == [{"op": "off", "target": "host:desktop", "args": ["tui"]}]
    if 2 in by_index:
        assert by_index[2]["alternative"] == [] and {x["reason"] for x in by_index[2]["unmatched"]} == {"union"}
    code, doc = run(flake, "spec", "batch", "--json", stdin=[dict(edits[1], here="set:studio")], monkeypatch=monkeypatch)
    assert code == 2 and doc["error"]["code"] == "graph_batch_invalid" and doc["error"]["index"] == 0


@needs_nix
@pytest.mark.parametrize("op", [OFF_TUI, {"op": "detach", "target": "set:studio", "args": ["base"]},
                                {"op": "detach", "target": "set:studio", "args": ["engine"]}])
def test_every_alternative_offered_changes_only_its_destination_as_the_edit_does(flake, monkeypatch, op):
    """Independently of the warning's own check: apply the edit, and each alternative,
    for real in clones of the flake, and compare the graphs."""
    code, doc = run(flake, "spec", op["op"], op["target"], *op["args"], "--json")
    assert code == 0
    [w] = doc["warnings"]
    assert w["alternative"], w
    clones = []

    def graph_after(edits):
        clone = flake.parent / f"clone-{len(clones)}"
        clones.append(clone)
        git(flake.parent, "clone", "-q", str(flake), str(clone))
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(edits)))
        assert ariadne("--flake", str(clone), "spec", "batch", "--yes", "--json")[0] == 0
        return graph.load(Config(repo=clone))

    before = graph.load(Config(repo=flake))
    wide = scope._changes(before, graph_after([op]))
    for alt in w["alternative"]:
        got = scope._changes(before, graph_after([alt]))
        host = scope._host_of(alt["target"])
        assert got and all(scope._host_of(r) == host for r in got), (alt, sorted(got))
        for r in got:
            assert scope._effect(got[r]) == scope._effect(wide[r]), (alt, r)
        if alt["target"].startswith("host:"):
            assert set(got) == {r for r in wide if scope._host_of(r) == host}
    for clone in clones:
        shutil.rmtree(clone)
