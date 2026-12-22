"""Operations (SPEC §1.6): the canonical form, trailers, applying ops to texts, the
commutation table, `ops commutes` and the `ops` field of `spec` results.

The `spec` tests use the fixture of test_graph_cli.py (a copy of nix/compiler/tests/repo
and loaders that return tests/fixtures/graph.json), so no Nix is needed.
"""

import io
import json
import random

import pytest

from ariadne import graph, ops
from ariadne.core import AriadneError
from test_graph_cli import DOC, as_json, ariadne, repo  # noqa: F401  (repo is a fixture)


def op(name, target, *args):
    return ops.canonical(name, target, list(args))


# --- canonical form ------------------------------------------------------------------

@pytest.mark.parametrize("raw, canon", [
    ("fast", '"fast"'), ('"fast"', '"fast"'), ("'fast'", '"fast"'), ("true", "true"), ("3", "3"),
    ("[ 1,2 ]", "[1, 2]"), ('["a",\'b\']', '["a", "b"]'), ("1.50", "1.5"), ("a b", '"a b"'),
    ('"ñ"', '"ñ"'), ('"a\\nb"', '"a\\nb"'), ("[]", "[]"), ("[[1], []]", "[[1], []]"),
])
def test_set_values_have_one_spelling(raw, canon):
    assert ops.canonical_value(raw) == canon
    assert ops.canonical_value(canon) == canon  # idempotent


def test_values_that_are_not_scalars_lists_or_maps_are_refused():
    for raw in ("1979-05-27", "{a = 1979-05-27}", "[1979-05-27]"):
        with pytest.raises(ops.OpError) as e:
            ops.canonical_value(raw)
        assert e.value.code == "ops_invalid"
    # a map is an inline table, one spelling (a whole map slot, SPEC §1.6)
    assert ops.canonical_value("{a=1,'b c'=\"x\"}") == '{ a = 1, "b c" = "x" }'
    assert ops.canonical_value("{}") == "{}"


@pytest.mark.parametrize("target, canon", [
    ("host:desktop", "host:desktop"), ("user:alice", "user:alice"), ("user:alice@laptop", "user:alice@laptop"),
    ("set:studio", "set:studio"),
])
def test_targets(target, canon):
    assert ops.canonical_target(target) == canon


@pytest.mark.parametrize("target", ["desktop", "host:", "user:@h", "user:a@", "box:x", 3])
def test_bad_targets(target):
    with pytest.raises(ops.OpError) as e:
        ops.canonical_target(target)
    assert e.value.code == "ops_invalid"


@pytest.mark.parametrize("target", ["set:..", "set:../x", "host:a/../b", "user:./u", "user:u@..", "set:a\\b"])
def test_targets_that_leave_the_spec_directories(target):
    """`spec` takes them (the graph decides what exists), but no file is read for them."""
    ops.canonical_target(target)
    for call in (lambda: ops.target_file(target), lambda: ops.from_json(op("on", target, "x"))):
        with pytest.raises(ops.OpError) as e:
            call()
        assert e.value.code == "ops_invalid"


@pytest.mark.parametrize("name, args", [
    ("set", ["engine.mode"]), ("set", ["engine", "1"]), ("add", ["engine.extra", 3]), ("frob", ["x"]),
    ("attach", [""]), ("unset", ["a.b.c.d"]), ("add", ["a.b.c", "x"]), ("remove", ["a.b.c", "x"]),
    ("set", ["a.b.", "1"]), ("unset", ["a..c"]), ("on", "x"),
])
def test_bad_ops(name, args):
    with pytest.raises(ops.OpError) as e:
        ops.canonical(name, "host:desktop", args)
    assert e.value.code == "ops_invalid"


def test_named_arguments_give_the_same_op():
    assert ops.canonical("set", "host:h", {"slot": "p.s", "value": "x"}) == op("set", "host:h", "p.s", '"x"')
    assert ops.canonical("attach", "set:s", {"name": "a/b"}) == op("attach", "set:s", "a/b")
    assert ops.canonical("add", "set:s", {"slot": "p.s", "item": "3"})["args"] == ["p.s", "3"]  # items stay strings


def test_trailer_is_one_line_of_compact_json_with_a_fixed_key_order():
    o = op("set", "user:alice@laptop", "tui.prompt", 'say "hi"\nthen go')
    line = ops.trailer(o)
    assert "\n" not in line
    assert line.startswith('Ariadne-Op: {"v":1,"op":"set","target":"user:alice@laptop","args":[')
    assert ops.from_json(json.loads(line.split(": ", 1)[1])) == o
    assert ops.dumps(dict(reversed(list(o.items())))) == ops.dumps(o)


def test_reading_an_op_checks_its_version():
    o = op("on", "host:h", "x")
    for v in (2, 0, "1", None):
        with pytest.raises(ops.OpError) as e:
            ops.from_json({**o, "v": v})
        assert e.value.code == "ops_version"
    with pytest.raises(ops.OpError) as e:
        ops.from_json({k: o[k] for k in ("op", "target", "args")})
    assert e.value.code == "ops_version"
    assert ops.from_json({k: o[k] for k in ("op", "target", "args")}, need_version=False) == o
    assert ops.from_json({**o, "label": "ignored"}) == o


def test_files_follow_the_compiler():
    assert ops.FILES == DOC["files"]
    for target, path in (("host:h", "hosts/h/host.toml"), ("user:u", "users/u/user.toml"),
                         ("user:u@h", "users/u/on/h.toml"), ("set:s", "sets/s.toml")):
        assert ops.target_file(target) == path
        assert ops.SPEC_FILE.match(path)
    for path in ("hosts/h/default.nix", "hosts/h/host.nix", "sets/a/b.toml", "users/u/on/x/h.toml", "flake.nix"):
        assert not ops.SPEC_FILE.match(path)


# --- applying ops --------------------------------------------------------------------

STUDIO = 'description = "Tools for the studio."  # kept\nuse = ["engine", "base"]\n\n[engine]\nextra = ["gimp"]\n'


@pytest.mark.parametrize("o, status, want", [
    (op("add", "set:s", "engine.extra", "gimp"), "already", STUDIO),
    (op("remove", "set:s", "engine.extra", "krita"), "already", STUDIO),
    (op("attach", "set:s", "base"), "already", STUDIO),
    (op("detach", "set:s", "tui"), "already", STUDIO),
    (op("on", "set:s", "tui"), "already", STUDIO),
    (op("unset", "set:s", "engine.mode"), "already", STUDIO),
    (op("set", "set:s", "engine.extra", '["gimp"]'), "already", STUDIO),
    (op("remove", "set:s", "engine.extra", "gimp"), "applied", STUDIO.replace('["gimp"]', "[]")),
    (op("unset", "set:s", "engine.extra"), "applied", STUDIO.replace('\n[engine]\nextra = ["gimp"]\n', "")),
    (op("off", "set:s", "tui"), "applied", STUDIO.replace('"base"]\n', '"base"]\noff = ["tui"]\n')),
])
def test_apply(o, status, want):
    assert ops.apply(STUDIO, o) == (want, status)


def test_apply_refuses_what_the_file_cannot_take():
    with pytest.raises(ops.OpError) as e:
        ops.apply("[engine]\nmode = 3\n", op("add", "set:s", "engine.mode", "x"))
    assert e.value.code == "ops_not_a_list"
    with pytest.raises(ops.OpError) as e:
        ops.apply('use = "x"\n', op("attach", "set:s", "y"))
    assert e.value.code == "ops_not_a_list"
    with pytest.raises(ops.OpError) as e:
        ops.apply("use = [\n", op("attach", "set:s", "y"))
    assert e.value.code == "ops_bad_file"
    with pytest.raises(ops.OpError) as e:
        ops.apply("engine.mode = 3\n", op("set", "set:s", "engine.mode", "4"))
    assert e.value.code == "ops_cannot_edit"


def test_apply_all_keeps_files_that_end_empty_absent():
    texts, st = ops.apply_all({}, [op("attach", "set:s", "a"), op("detach", "set:s", "a")])
    assert (texts, st) == ({"sets/s.toml": None}, ["applied", "applied"])
    assert ops.apply_all({}, [op("unset", "set:s", "p.q")]) == ({"sets/s.toml": None}, ["already"])
    assert ops.apply_all({"sets/s.toml": "a = 1\n"}, [op("unset", "set:s", "p.q")])[0] == {"sets/s.toml": "a = 1\n"}
    with pytest.raises(ops.ReplayError) as e:
        ops.apply_all({"sets/s.toml": "x = [\n"}, [op("on", "host:h", "x"), op("on", "set:s", "x")])
    assert (e.value.index, e.value.code) == (1, "ops_bad_file")


# The pure path and `spec` agree: for random edits on the fixture repo, plan_edit's new
# text is ops.apply's, and where plan_edit says graph_noop (or the value is the same),
# apply says "already".
def _random_edit(rnd):
    targets = ["host:desktop", "host:laptop", "user:alice", "user:alice@laptop", "set:studio", "set:base", "set:old"]
    nodes_ = sorted(graph.nodes(DOC))
    slots = [f"{p['name']}.{s}" for p in DOC["catalog"] for s in p["slots"]]
    name = rnd.choice(list(graph.OP_ARGS))
    target = rnd.choice(targets)
    if name in ("attach", "detach", "off", "on"):
        return name, target, {"name": rnd.choice(nodes_)}
    if name in ("new-set", "describe"):  # the set ops (their target kind is checked by both)
        key = "description" if name == "new-set" else "text"
        return name, rnd.choice(targets[4:] + ["set:fresh"]), {key: rnd.choice(["", "Tools.", "Tools for the studio."])}
    if name == "rm-set":
        return name, rnd.choice(targets[4:] + ["set:fresh"]), {}
    if name in ("take", "untake"):
        return name, rnd.choice(targets[:2]), {"set": rnd.choice(["studio", "old"]), "role": "server"}
    slot = rnd.choice(slots)
    if name == "set":
        return name, target, {"slot": slot, "value": rnd.choice(["true", "3", "x", '["gimp"]', '["a", "b"]'])}
    if name == "unset":
        return name, target, {"slot": slot}
    return name, target, {"slot": slot, "item": rnd.choice(["gimp", "krita", "x"])}


def test_apply_is_what_spec_writes(repo):  # noqa: F811
    rnd = random.Random(7)
    agreed = 0
    for _ in range(600):
        name, target, args = _random_edit(rnd)
        ref, value = graph.op_value(name, {k: v for k, v in args.items()})
        o = ops.canonical(name, target, {k: v for k, v in args.items() if v != "" or name != "new-set"})
        path = ops.target_file(o["target"])
        full = repo / path
        old = full.read_text() if full.exists() else None
        try:
            want = graph.plan_edit(DOC, name, target, ref, value, repo=repo)
        except AriadneError as e:
            if e.code == "graph_noop":
                assert ops.apply(old, o)[1] == "already", (name, target, args)
            continue  # the graph's checks (names, scopes, Nix): not the file's
        assert want["path"] == path
        new, status = ops.apply(old, o)
        assert new == want["new"], (name, target, args)
        assert status == "applied" or name in ("set", "describe")
        agreed += 1
    assert agreed > 60


@pytest.mark.parametrize("target", ["set:../x", "host:a/../b", "user:u@..", "set:a\\b"])
def test_spec_refuses_a_target_whose_file_would_leave_the_spec_directories(repo, target):  # noqa: F811
    # plan_edit edits through ops.apply, so it names files the way ops do
    with pytest.raises(AriadneError) as e:
        graph.plan_edit(DOC, "off", target, None, "tui", repo=repo)
    assert e.value.code in ("graph_bad_target", "graph_unknown_host", "graph_unknown_user")
    if target.startswith("set:"):
        assert e.value.code == "graph_bad_target"


# --- commutation ---------------------------------------------------------------------

H = "host:h"


@pytest.mark.parametrize("a, b, result", [
    # different keys
    (op("set", H, "p.a", "1"), op("set", H, "p.b", "2"), "independent"),
    (op("set", H, "p.a", "1"), op("set", "host:g", "p.a", "2"), "independent"),
    (op("set", "user:u", "p.a", "1"), op("set", "user:u@h", "p.a", "2"), "independent"),
    (op("set", "set:s", "p.a", "1"), op("set", H, "p.a", "2"), "independent"),
    (op("attach", H, "x"), op("off", H, "x"), "independent"),
    (op("unset", H, "p.a"), op("add", H, "p.b", "x"), "independent"),
    (op("add", H, "p.a", "x"), op("add", H, "q.a", "x"), "independent"),
    # same list, different elements
    (op("add", H, "p.a", "x"), op("add", H, "p.a", "y"), "independent"),
    (op("add", H, "p.a", "x"), op("remove", H, "p.a", "y"), "independent"),
    (op("attach", H, "x"), op("detach", H, "y"), "independent"),
    (op("off", H, "x"), op("off", H, "y"), "independent"),
    # same effect
    (op("add", H, "p.a", "x"), op("add", H, "p.a", "x"), "same"),
    (op("remove", H, "p.a", "x"), op("remove", H, "p.a", "x"), "same"),
    (op("attach", H, "x"), op("attach", H, "x"), "same"),
    (op("on", H, "x"), op("on", H, "x"), "same"),
    (op("set", H, "p.a", "x"), op("set", H, "p.a", '"x"'), "same"),
    (op("unset", H, "p.a"), op("unset", H, "p.a"), "same"),
    # clashes
    (op("add", H, "p.a", "x"), op("remove", H, "p.a", "x"), "clash"),
    (op("attach", H, "x"), op("detach", H, "x"), "clash"),
    (op("off", H, "x"), op("on", H, "x"), "clash"),
    (op("set", H, "p.a", "1"), op("set", H, "p.a", "2"), "clash"),
    (op("set", H, "p.a", "1"), op("set", H, "p.a", "1.0"), "clash"),
    (op("set", H, "p.a", "1"), op("unset", H, "p.a"), "clash"),
    (op("set", H, "p.a", '["x"]'), op("add", H, "p.a", "x"), "clash"),
    (op("unset", H, "p.a"), op("remove", H, "p.a", "x"), "clash"),
])
def test_commutation_table(a, b, result):
    assert ops.commutes(a, b) == result
    assert ops.commutes(b, a) == result


def test_ops_commutes_on_the_command_line(monkeypatch):
    a = {"op": "add", "target": H, "args": ["p.a", "x"]}
    b = {"v": 1, "op": "remove", "target": H, "args": ["p.a", "x"]}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps([a, b])))
    code, doc = as_json("ops", "commutes")
    assert code == 0
    assert doc == {"schema": 2, "op": "commutes", "version": 1, "result": "clash",
                   "ops": [{"v": 1, **a}, b], "keys": [["hosts/h/host.toml", "p.a"]] * 2, "needs": [False, False]}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps([a, {**a, "args": ["p.a", "y"]}])))
    assert ariadne("ops", "commutes") == (0, "independent\n")
    for bad in ("nope", "[1]", json.dumps([a, {**b, "v": 9}])):
        monkeypatch.setattr("sys.stdin", io.StringIO(bad))
        code, doc = as_json("ops", "commutes")
        assert code == 2 and doc["error"]["code"] in ("ops_invalid", "ops_version")


# --- the `ops` field of spec results (the hook in graph.py) ------------------------

def test_spec_results_carry_their_op(repo):  # noqa: F811
    code, doc = as_json("spec", "set", "user:alice", "tui.theme", "dark")
    assert code == 0, doc
    assert doc["ops"] == [{"v": 1, "op": "set", "target": "user:alice", "args": ["tui.theme", '"dark"']}]
    code, doc = as_json("spec", "off", "user:alice@laptop", "tui/aliases")
    assert doc["ops"] == [op("off", "user:alice@laptop", "tui/aliases")]


def test_batch_results_carry_every_op_in_order(repo, monkeypatch):  # noqa: F811
    edits = [{"op": "add", "target": "set:studio", "args": ["engine.extra", "krita"], "label": "x"},
             {"op": "remove", "target": "set:studio", "args": ["engine.extra", "krita"]},
             {"op": "set", "target": "user:alice@laptop", "args": ["tui.theme", "'dark'"]}]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(edits)))
    code, doc = as_json("spec", "batch")
    assert code == 0, doc
    assert doc["ops"] == [op("add", "set:studio", "engine.extra", "krita"),
                          op("remove", "set:studio", "engine.extra", "krita"),
                          op("set", "user:alice@laptop", "tui.theme", '"dark"')]
    # Replaying the ops gives the batch's files: the same code path.
    texts = {f["file"]: (None if f["created"] else (repo / f["file"]).read_text()) for f in doc["files"]}
    got, _ = ops.apply_all(texts, doc["ops"])
    planned = graph.plan_batch(DOC, graph.parse_batch(json.dumps(edits)), repo=repo)
    assert {p["path"]: p["new"] for p in planned} == {k: v for k, v in got.items() if k in texts}
