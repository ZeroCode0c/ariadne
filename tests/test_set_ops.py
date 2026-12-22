"""The set and role ops (SPEC §1.4, §1.6, §1.9): `new-set`, `rm-set`, `describe`,
`take` and `untake`.

- The pure file step (ops.apply / apply_all): what each op writes, when it is `already`,
  and whether a file exists along a sequence (an empty set file `new-set` made is a file).
- Properties over random sequences that mix them with the first eight ops: ops that do
  not clash give the same data in any order, `same` ops have one effect, `commutes` is
  symmetric, independent ops keep their status, twice is once with `--idempotent`.
- `spec` on the compiler's fixture repos (the graph from tests/fixtures, no Nix): the
  checks (names, existence, use, roles, reach, the Nix spec), batches that create, wire
  and delete in one go, `--expect` with a deleted file, `--base` on a real worktree.
- `ops infer` round trips (exact when the ops reproduce the bytes), replay with the
  dependency on `new-set`, the scope warning for `untake` (and none for `rm-set`).
"""

import copy
import io
import itertools
import json
import random
import tomllib
from pathlib import Path

import pytest

from conftest import ROOT, load_fixture
from ariadne import cli, graph, infer, ops, replay, scope
from ariadne.core import AriadneError, Config
from test_graph_cli import DOC, as_json, ariadne, repo  # noqa: F401  (repo is a fixture)
from test_ops_git import commit, git, only, write

ROLES = load_fixture("graphs/roles.json")
ROLES_REPO = ROOT / "nix" / "compiler" / "tests" / "repo-roles"


def op(name, target, *args):
    return ops.canonical(name, target, list(args))


def on_disk(doc, root):
    """A loader that, like the compiler, has only the sets whose file is there (or that
    the Nix spec defines)."""
    def load(cfg):
        d = copy.deepcopy(doc)
        for name in list(d["sets"]):
            if not (root / f"sets/{name}.toml").exists() and not d["sets"][name]["spec_files"]["nix"]:
                del d["sets"][name]
        for f in sorted(root.glob("sets/*.toml")):
            d["sets"].setdefault(f.stem, {"path": f"sets/{f.stem}.toml", "description": "", "use": [], "off": [],
                                          "values": {}, "used_by": [], "from": {}, "roles": {},
                                          "spec_files": {"toml": f"sets/{f.stem}.toml", "nix": None}})
        return d
    return load


@pytest.fixture
def roles_repo(tmp_path, monkeypatch):
    """A copy of repo-roles (TOML side), and a loader that returns its graph."""
    root = tmp_path / "roles"
    for f in ROLES_REPO.rglob("*.toml"):
        dest = root / f.relative_to(ROLES_REPO)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(f.read_text())
    monkeypatch.setattr(graph, "load_config", lambda flake=None: Config(repo=root))
    monkeypatch.setattr(graph, "load", lambda cfg: copy.deepcopy(ROLES))
    return root


def batch(monkeypatch, edits, *flags):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(edits)))
    return as_json("spec", "batch", *flags)


# --- the format ----------------------------------------------------------------------

def test_canonical_forms():
    assert op("new-set", "set:s") == {"v": 1, "op": "new-set", "target": "set:s", "args": []}
    assert op("new-set", "set:s", "") == op("new-set", "set:s")  # an empty description is none
    assert op("new-set", "set:s", "Tools")["args"] == ["Tools"]
    assert op("describe", "set:s", "")["args"] == [""]  # describe "" removes the key: it stays
    assert op("take", "host:h", "watch", "server")["args"] == ["watch", "server"]
    assert ops.canonical("take", "host:h", {"set": "w", "role": "r"}) == op("take", "host:h", "w", "r")
    assert ops.canonical("new-set", "set:s", {"description": None}) == op("new-set", "set:s")
    assert ops.from_json(json.loads(ops.dumps(op("rm-set", "set:s")))) == op("rm-set", "set:s")
    assert list(ops.OP_ARGS)[8:] == ["new-set", "rm-set", "describe", "take", "untake"]


@pytest.mark.parametrize("name, target, args", [
    ("new-set", "host:h", []), ("rm-set", "user:u", []), ("describe", "user:u@h", ["x"]),
    ("take", "set:s", ["w", "r"]), ("untake", "user:u", ["w", "r"]),  # the wrong kind of target
    ("take", "host:h", ["w"]), ("take", "host:h", ["", "r"]), ("untake", "host:h", ["w", ""]),
    ("rm-set", "set:s", ["x"]), ("new-set", "set:s", ["a", "b"]), ("describe", "set:s", []),
])
def test_malformed_set_ops_are_refused(name, target, args):
    with pytest.raises(ops.OpError) as e:
        ops.canonical(name, target, args)
    assert e.value.code == "ops_invalid"


def test_an_older_reader_calls_a_new_op_invalid_and_the_commit_manual():
    """The decision of SPEC §1.6: the vocabulary grows within v1. A reader without the new
    ops (modelled by removing one from OP_ARGS) refuses it as ops_invalid, never misreads."""
    trailer = json.loads(ops.dumps(op("new-set", "set:s", "Tools")))
    saved = dict(ops.OP_ARGS)
    try:
        del ops.OP_ARGS["new-set"]
        with pytest.raises(ops.OpError) as e:
            ops.from_json(trailer)
        assert e.value.code == "ops_invalid"
    finally:
        ops.OP_ARGS.clear()
        ops.OP_ARGS.update(saved)


# --- the file step -------------------------------------------------------------------

HOST = 'users = []\nuse = ["watch"]\n\n[take]\nwatch = "viewer"  # kept\n\n[beacon]\nport = 9000\n'


@pytest.mark.parametrize("text, o, want, status", [
    (None, op("new-set", "set:s"), "", "applied"),
    (None, op("new-set", "set:s", "Tools"), 'description = "Tools"\n', "applied"),
    ("", op("new-set", "set:s"), "", "already"),
    ('description = "Tools"\n', op("new-set", "set:s", "Tools"), 'description = "Tools"\n', "already"),
    ('use = ["x"]\n', op("new-set", "set:s"), 'use = ["x"]\n', "already"),
    ('use = ["x"]\n', op("rm-set", "set:s"), None, "applied"),
    ("not toml [", op("rm-set", "set:s"), None, "applied"),  # removing needs no parse
    (None, op("rm-set", "set:s"), None, "already"),
    ('use = ["x"]\n', op("describe", "set:s", "Tools"), 'use = ["x"]\ndescription = "Tools"\n', "applied"),
    ('description = "a"  # c\nuse = []\n', op("describe", "set:s", "b"), 'description = "b"  # c\nuse = []\n', "applied"),
    ("description = 'a'\n", op("describe", "set:s", "a"), 'description = "a"\n', "already"),  # rewritten, like set
    ('description = "a"\nuse = []\n', op("describe", "set:s", ""), "use = []\n", "applied"),
    ("use = []\n", op("describe", "set:s", ""), "use = []\n", "already"),
    (HOST, op("take", "host:h", "watch", "server"), HOST.replace('"viewer"', '["viewer", "server"]'), "applied"),
    (HOST, op("take", "host:h", "watch", "viewer"), HOST, "already"),
    (HOST, op("untake", "host:h", "watch", "server"), HOST, "already"),
    (HOST, op("untake", "host:h", "watch", "viewer"), 'users = []\nuse = ["watch"]\n\n[beacon]\nport = 9000\n', "applied"),
    (HOST, op("take", "host:h", "party", "x"), HOST.replace('# kept\n', '# kept\nparty = "x"\n'), "applied"),
    (HOST.replace('"viewer"', '["viewer", "server"]'), op("untake", "host:h", "watch", "viewer"),
     HOST.replace('"viewer"', '"server"'), "applied"),  # one role left: a string again
    ('users = []\n', op("take", "host:h", "watch", "server"), 'users = []\n\n[take]\nwatch = "server"\n', "applied"),
    (HOST.replace('"viewer"', '["viewer"]'), op("take", "host:h", "watch", "viewer"),
     HOST.replace('"viewer"', '["viewer"]'), "already"),  # a one-role list is left as written
])
def test_apply(text, o, want, status):
    assert ops.apply(text, o) == (want, status)


def test_apply_refuses_what_the_file_cannot_take():
    for text, o, code in [
        ('description = "a"\n', op("new-set", "set:s", "b"), "ops_set_exists"),
        ("description = 3\n", op("new-set", "set:s", "b"), "ops_set_exists"),
        ("[take]\nwatch = 3\n", op("take", "host:h", "watch", "r"), "ops_not_a_list"),
        ("[take]\nwatch = [1]\n", op("untake", "host:h", "watch", "r"), "ops_not_a_list"),
        ("take = 3\n", op("take", "host:h", "watch", "r"), "ops_cannot_edit"),
        ('take = { watch = "a" }\n', op("take", "host:h", "watch", "r"), "ops_cannot_edit"),
        ("users = []\n", op("take", "host:h", "my set", "r"), "ops_cannot_edit"),  # not a bare key
    ]:
        with pytest.raises(ops.OpError) as e:
            ops.apply(text, o)
        assert e.value.code == code, (text, o)


def test_a_file_exists_along_a_sequence():
    S = "sets/s.toml"
    seqs = [
        ([op("new-set", "set:s")], None, ""),  # an empty set file is a file
        ([op("new-set", "set:s"), op("attach", "set:s", "a"), op("detach", "set:s", "a")], None, ""),
        ([op("attach", "set:s", "a"), op("detach", "set:s", "a")], None, None),  # only written into: gone
        ([op("new-set", "set:s"), op("rm-set", "set:s")], None, None),
        ([op("rm-set", "set:s")], 'use = ["a"]\n', None),
        ([op("rm-set", "set:s"), op("attach", "set:s", "b")], 'use = ["a"]\n', 'use = ["b"]\n'),
        ([op("rm-set", "set:s"), op("attach", "set:s", "b"), op("detach", "set:s", "b")], 'use = ["a"]\n', None),
        ([op("rm-set", "set:s"), op("new-set", "set:s", "T")], 'use = ["a"]\n', 'description = "T"\n'),
        ([op("attach", "set:s", "a"), op("detach", "set:s", "a"), op("new-set", "set:s")], None, ""),
        ([op("detach", "set:s", "a")], 'use = ["a"]\n', ""),  # it was there: it stays, empty
    ]
    for seq, start, want in seqs:
        got, _ = ops.apply_all({S: start}, seq)
        assert got[S] == want, (seq, start)
    assert ops.apply_all({S: None}, [op("new-set", "set:s"), op("new-set", "set:s")])[1] == ["applied", "already"]
    assert ops.apply_all({S: None}, [op("rm-set", "set:s")])[1] == ["already"]


# --- commutation ---------------------------------------------------------------------

H, S = "host:h", "set:s"


@pytest.mark.parametrize("a, b, result", [
    (op("take", H, "w", "r"), op("take", H, "w", "r"), "same"),
    (op("untake", H, "w", "r"), op("untake", H, "w", "r"), "same"),
    (op("take", H, "w", "r"), op("untake", H, "w", "r"), "clash"),
    (op("take", H, "w", "r"), op("take", H, "w", "q"), "independent"),
    (op("take", H, "w", "r"), op("untake", H, "v", "r"), "independent"),
    (op("take", H, "w", "r"), op("take", "host:g", "w", "r"), "independent"),
    (op("take", H, "w", "r"), op("attach", H, "w"), "independent"),
    (op("describe", S, "a"), op("describe", S, "a"), "same"),
    (op("describe", S, "a"), op("describe", S, "b"), "clash"),
    (op("describe", S, "a"), op("describe", S, ""), "clash"),
    (op("describe", S, "a"), op("attach", S, "x"), "independent"),
    (op("describe", S, "a"), op("set", S, "p.a", "1"), "independent"),
    (op("new-set", S), op("new-set", S), "same"),
    (op("new-set", S, "a"), op("new-set", S, "a"), "same"),
    (op("rm-set", S), op("rm-set", S), "same"),
    (op("new-set", S), op("new-set", S, "a"), "clash"),
    (op("new-set", S, "a"), op("new-set", S, "b"), "clash"),
    (op("new-set", S), op("rm-set", S), "clash"),
    (op("new-set", S), op("attach", S, "x"), "clash"),
    (op("new-set", S), op("describe", S, "x"), "clash"),
    (op("rm-set", S), op("set", S, "p.a", "1"), "clash"),
    (op("rm-set", S), op("attach", H, "s"), "clash"),
    (op("rm-set", S), op("detach", "set:t", "s"), "clash"),
    (op("rm-set", S), op("off", "user:u", "s/server"), "clash"),
    (op("rm-set", S), op("on", "user:u@h", "s"), "clash"),
    (op("rm-set", S), op("take", H, "s", "r"), "clash"),
    (op("rm-set", S), op("untake", H, "s", "r"), "clash"),
    (op("new-set", S), op("attach", H, "s"), "independent"),  # but it needs it
    (op("new-set", S), op("take", H, "s", "r"), "independent"),
    (op("rm-set", S), op("attach", H, "t"), "independent"),
    (op("rm-set", S), op("attach", H, "sx"), "independent"),  # another name, not a prefix
    (op("rm-set", S), op("new-set", "set:t"), "independent"),
    (op("rm-set", S), op("set", H, "s.a", "1"), "independent"),  # a slot, not a name
])
def test_commutation_table(a, b, result):
    assert ops.commutes(a, b) == result
    assert ops.commutes(b, a) == result


@pytest.mark.parametrize("a, b, yes", [
    (op("attach", H, "s"), op("new-set", S), True),
    (op("off", H, "s/r"), op("new-set", S), True),
    (op("take", H, "s", "r"), op("new-set", S), True),
    (op("attach", S, "x"), op("new-set", S), True),
    (op("describe", S, "x"), op("new-set", S), True),
    (op("attach", H, "t"), op("new-set", S), False),
    (op("new-set", S), op("attach", H, "s"), False),
    (op("rm-set", S), op("new-set", S), False),
    (op("new-set", S), op("new-set", S), False),
    (op("attach", H, "s"), op("rm-set", S), False),
])
def test_needs(a, b, yes):
    assert ops.needs(a, b) is yes


def test_ops_commutes_says_what_needs_what(monkeypatch):
    pair = [op("attach", H, "s"), op("new-set", S)]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(pair)))
    code, doc = as_json("ops", "commutes")
    assert code == 0 and doc["result"] == "independent" and doc["needs"] == [True, False]
    assert doc["keys"] == [["hosts/h/host.toml", "use"], ["sets/s.toml", "*"]]


# --- properties over sequences mixing every op ---------------------------------------

FILES = {
    "hosts/h/host.toml": 'users = ["u"]\nuse = ["s", "x"]\noff = ["y"]\n\n[take]\ns = "server"\n\n[p]\na = 1\n',
    "hosts/g/host.toml": 'users = []\n',
    "sets/s.toml": 'description = "a set"\nuse = ["x"]\n\n[p]\nl = []\n',
    "sets/t.toml": None,
    "users/u/user.toml": 'use = ["t"]\n',
}
TARGETS = ["host:h", "host:g", "set:s", "set:t", "user:u"]
SETS, ROLE_NAMES, NODES = ["s", "t"], ["server", "viewer"], ["x", "y", "s", "t", "s/server"]


def random_op(rnd):
    name = rnd.choice(list(ops.OP_ARGS))
    if name in ("new-set", "rm-set", "describe"):
        target = f"set:{rnd.choice(SETS)}"
        if name == "rm-set":
            return op(name, target)
        return op(name, target, *rnd.choice([[], ["a set"], ["other"]] if name == "new-set" else [["a set"], ["other"], [""]]))
    if name in ("take", "untake"):
        return op(name, rnd.choice(["host:h", "host:g"]), rnd.choice(SETS), rnd.choice(ROLE_NAMES))
    target = rnd.choice(TARGETS)
    if name in ("attach", "detach", "off", "on"):
        return op(name, target, rnd.choice(NODES))
    if name in ("add", "remove"):
        return op(name, target, "p.l", rnd.choice(["one", "two"]))
    if name == "unset":
        return op(name, target, rnd.choice(["p.a", "p.l"]))
    return op(name, target, "p.a", rnd.choice(["1", "2"]))


def data(texts):
    return {p: (None if v is None else tomllib.loads(v)) for p, v in texts.items()}


def normal(d, keys):
    """Sort the lists several insertions land in (in the order they ran), and read a
    `[take]` entry as a list of roles, as the compiler does."""
    out = {}
    for path, doc in d.items():
        if doc is None:
            out[path] = None
            continue
        doc = {k: (dict(v) if isinstance(v, dict) else v) for k, v in doc.items()}
        if isinstance(doc.get("take"), dict):
            doc["take"] = {s: sorted(ops.roles_of(v) or []) for s, v in doc["take"].items()}
        for p, k in keys:
            if p == path and "." in k:
                prim, _, slot = k.partition(".")
                if isinstance(doc.get(prim), dict) and isinstance(doc[prim].get(slot), list):
                    doc[prim][slot] = sorted(doc[prim][slot])
            elif p == path and isinstance(doc.get(k), list):
                doc[k] = sorted(doc[k])
        out[path] = doc
    return out


def non_clashing(rnd, n):
    chosen = []
    for _ in range(n * 6):
        o = random_op(rnd)
        if all(ops.commutes(o, c) != "clash" for c in chosen):
            try:  # keep only what applies to the start (a set file that has a description, say)
                ops.apply_all(FILES, chosen + [o])
            except ops.ReplayError:
                continue
            chosen.append(o)
        if len(chosen) == n:
            break
    return chosen


@pytest.mark.parametrize("seed", range(40))
def test_non_clashing_ops_give_the_same_data_in_any_order(seed):
    rnd = random.Random(9000 + seed)
    for _ in range(20):
        seq = non_clashing(rnd, rnd.randint(2, 5))
        first, _ = ops.apply_all(FILES, seq)
        many = {ops.key(o) for o in seq if o["op"] in ops.ADDING}
        perms = list(itertools.permutations(seq)) if len(seq) <= 4 else [rnd.sample(seq, len(seq)) for _ in range(12)]
        for perm in perms:
            try:
                got, _ = ops.apply_all(FILES, list(perm))
            except ops.ReplayError as e:  # pragma: no cover - a clash the table missed
                raise AssertionError((seed, seq, perm, e.message))
            assert normal(data(got), many) == normal(data(first), many), (seed, seq, perm)


@pytest.mark.parametrize("seed", range(20))
def test_same_ops_have_one_effect_and_independent_ones_keep_their_status(seed):
    rnd = random.Random(7000 + seed)
    same = independent = 0
    for _ in range(400):
        a = random_op(rnd)
        b = dict(a) if rnd.random() < 0.3 else random_op(rnd)
        assert ops.commutes(a, b) == ops.commutes(b, a)
        result = ops.commutes(a, b)
        try:
            once, _ = ops.apply_all(FILES, [a])
            ab, st_ab = ops.apply_all(FILES, [a, b])
            ba, st_ba = ops.apply_all(FILES, [b, a])
        except ops.ReplayError:
            continue
        if result == "same":
            same += 1
            assert ab == once and st_ab[1] == "already", (a, b)
        elif result == "independent":
            independent += 1
            assert st_ab == st_ba[::-1], (a, b)
    assert same and independent


def test_clashes_of_the_new_rows_are_real_somewhere():
    rnd = random.Random(3)
    kinds = set()
    for _ in range(6000):
        a, b = random_op(rnd), random_op(rnd)
        if ops.commutes(a, b) != "clash":
            continue
        try:
            ab, sab = ops.apply_all(FILES, [a, b])
            ba, sba = ops.apply_all(FILES, [b, a])
        except ops.ReplayError:
            kinds.add(tuple(sorted((a["op"], b["op"]))))  # one order cannot even apply
            continue
        if data(ab) != data(ba) or sorted(sab) != sorted(sba):
            kinds.add(tuple(sorted((a["op"], b["op"]))))
    assert {("take", "untake"), ("describe", "describe"), ("new-set", "rm-set"), ("new-set", "new-set"),
            ("attach", "new-set"), ("attach", "rm-set"), ("describe", "rm-set")} <= kinds


# --- spec: new-set, describe, rm-set on the fixture repo -----------------------------

def test_new_set_creates_a_file_the_flake_sees(repo, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(graph, "_git", lambda r, *argv: calls.append(argv))
    code, doc = as_json("spec", "new-set", "set:music", "--yes")
    assert code == 0, doc
    assert (repo / "sets/music.toml").read_text() == "" and doc["created"] and not doc["deleted"]
    assert doc["ops"] == [op("new-set", "set:music")] and doc["old_sha256"] is None
    assert ("add", "--intent-to-add", "--", "sets/music.toml") in calls
    assert doc["diff"] == "--- /dev/null\n+++ b/sets/music.toml\n"
    code, doc = as_json("spec", "new-set", "set:radio", "Things that play.", "--yes")
    assert (repo / "sets/radio.toml").read_text() == 'description = "Things that play."\n'
    assert doc["ops"] == [op("new-set", "set:radio", "Things that play.")]


@pytest.mark.parametrize("name, code", [
    ("engine", "graph_name_taken"), ("tui", "graph_name_taken"),
    ("use", "graph_bad_name"), ("take", "graph_bad_name"), ("roles", "graph_bad_name"),
    ("a/b", "graph_bad_name"), ("..", "graph_bad_name"), ("a\\b", "graph_bad_name"), ("a\nb", "graph_bad_name"),
])
def test_new_set_takes_the_names_the_compiler_takes(repo, name, code):  # noqa: F811
    got, doc = as_json("spec", "new-set", f"set:{name}")
    assert got == 2 and doc["error"]["code"] == code, doc


def test_a_set_may_share_its_name_with_a_machine_or_a_user(repo):  # noqa: F811
    for name in ("desktop", "alice", "música", "with space"):
        code, doc = as_json("spec", "new-set", f"set:{name}")
        assert code == 0 and doc["created"], doc


def test_new_set_of_a_set_that_exists(repo):  # noqa: F811
    before = (repo / "sets/studio.toml").read_bytes()
    assert as_json("spec", "new-set", "set:studio")[1]["error"]["code"] == "graph_noop"
    code, doc = as_json("spec", "new-set", "set:studio", "--idempotent", "--yes")
    assert code == 0 and doc["status"] == "already" and not doc["created"]
    code, doc = as_json("spec", "new-set", "set:studio", "Tools for the studio.", "--idempotent")
    assert code == 0 and doc["status"] == "already"
    code, doc = as_json("spec", "new-set", "set:studio", "Other.", "--idempotent")
    assert code == 2 and doc["error"]["code"] == "graph_set_exists"
    assert (repo / "sets/studio.toml").read_bytes() == before


def test_describe(repo):  # noqa: F811
    code, doc = as_json("spec", "describe", "set:base", "The basics.", "--yes")
    assert code == 0 and (repo / "sets/base.toml").read_text() == 'use = ["tui"]\ndescription = "The basics."\n'
    code, doc = as_json("spec", "describe", "set:old", "", "--yes")
    assert code == 0 and (repo / "sets/old.toml").read_text() == 'use = ["tui"]\n'
    assert as_json("spec", "describe", "set:old", "")[1]["error"]["code"] == "graph_noop"
    assert as_json("spec", "describe", "set:old", "", "--idempotent")[1]["status"] == "already"
    assert as_json("spec", "describe", "set:base", "The basics.", "--idempotent")[1]["status"] == "already"
    assert as_json("spec", "describe", "set:base", "The basics.")[1]["status"] == "changed"  # like set
    assert as_json("spec", "describe", "set:nope", "x")[1]["error"]["code"] == "graph_unknown_set"
    assert as_json("spec", "describe", "host:desktop", "x")[1]["error"]["code"] == "graph_bad_target"


def test_rm_set_deletes_a_set_nothing_uses(repo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(graph, "_git", lambda r, *argv: None)
    monkeypatch.setattr(graph, "load", on_disk(DOC, repo))
    before = (repo / "sets/old.toml").read_bytes()
    code, doc = as_json("spec", "rm-set", "set:old")
    assert code == 0 and doc["deleted"] and doc["sha256"] is None and (repo / "sets/old.toml").exists()
    assert doc["diff"].startswith("--- a/sets/old.toml\n+++ /dev/null\n")
    code, doc = as_json("spec", "rm-set", "set:old", "--yes")
    assert code == 0 and doc["written"] and not (repo / "sets/old.toml").exists()
    assert doc["ops"] == [op("rm-set", "set:old")] and doc["warnings"] == []
    assert as_json("spec", "rm-set", "set:old")[1]["error"]["code"] == "graph_noop"
    assert as_json("spec", "rm-set", "set:old", "--idempotent")[1]["status"] == "already"
    # its old hash says what was removed; `absent` is what the next caller expects
    code, doc = as_json("spec", "new-set", "set:old", "Back.", "--expect", "sets/old.toml=absent", "--yes")
    assert code == 0 and (repo / "sets/old.toml").read_text() == 'description = "Back."\n'
    assert before != (repo / "sets/old.toml").read_bytes()


def test_rm_set_is_refused_while_anything_uses_it(repo):  # noqa: F811
    code, doc = as_json("spec", "rm-set", "set:studio")
    assert code == 2 and doc["error"]["code"] == "graph_set_in_use"
    assert doc["error"]["used_in"] == [{"file": "hosts/desktop/host.toml", "key": "use", "name": "studio"},
                                       {"file": "users/alice/user.toml", "key": "use", "name": "studio"}]
    assert as_json("spec", "rm-set", "set:base")[1]["error"]["used_in"] == [
        {"file": "sets/studio.toml", "key": "use", "name": "base"}]
    # a cut counts (a dangling one is refused too, not cleaned up), and so does a host the
    # graph does not build
    write(repo, "users/alice/on/laptop.toml", 'off = ["old"]\n')
    write(repo, "hosts/spare/host.toml", 'users = []\nuse = ["old"]\n')
    assert as_json("spec", "rm-set", "set:old")[1]["error"]["used_in"] == [
        {"file": "hosts/spare/host.toml", "key": "use", "name": "old"},
        {"file": "users/alice/on/laptop.toml", "key": "off", "name": "old"}]


def test_one_batch_frees_a_set_and_deletes_it(repo, monkeypatch):  # noqa: F811
    edits = [{"op": "detach", "target": "host:desktop", "args": ["studio"]},
             {"op": "detach", "target": "user:alice", "args": ["studio"]},
             {"op": "rm-set", "target": "set:studio", "args": []}]
    code, doc = batch(monkeypatch, edits[2:])
    assert code == 2 and doc["error"]["code"] == "graph_set_in_use" and doc["error"]["index"] == 0
    assert len(doc["error"]["used_in"]) == 2
    code, doc = batch(monkeypatch, edits, "--yes")
    assert code == 0, doc
    assert [(f["file"], f["created"], f["deleted"]) for f in doc["files"]] == [
        ("hosts/desktop/host.toml", False, False), ("users/alice/user.toml", False, False),
        ("sets/studio.toml", False, True)]
    assert not (repo / "sets/studio.toml").exists() and doc["files"][2]["sha256"] is None
    # ... and once it is gone, a later edit of the batch cannot name it
    code, doc = batch(monkeypatch, [{"op": "rm-set", "target": "set:old", "args": []},
                                    {"op": "attach", "target": "host:laptop", "args": ["old"]}])
    assert code == 2 and (doc["error"]["code"], doc["error"]["index"]) == ("graph_unknown_node", 1)


def test_one_batch_creates_wires_and_deletes(repo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(graph, "load", on_disk(DOC, repo))
    make = [{"op": "new-set", "target": "set:music", "args": ["Music."]},
            {"op": "attach", "target": "set:music", "args": ["tui"]},
            {"op": "new-set", "target": "set:shell", "args": []},
            {"op": "attach", "target": "set:music", "args": ["shell"]},
            {"op": "attach", "target": "host:laptop", "args": ["music"]},
            {"op": "off", "target": "user:alice@laptop", "args": ["music"]}]
    code, doc = batch(monkeypatch, make, "--yes")
    assert code == 0, doc
    assert (repo / "sets/music.toml").read_text() == 'description = "Music."\nuse = ["tui", "shell"]\n'
    assert (repo / "sets/shell.toml").read_text() == ""  # an empty set is a file
    assert [f["file"] for f in doc["files"] if f["created"]] == ["sets/music.toml", "sets/shell.toml",
                                                                  "users/alice/on/laptop.toml"]
    # undo it all in one go: the uses first, then the sets
    unmake = [{"op": "on", "target": "user:alice@laptop", "args": ["music"]},
              {"op": "detach", "target": "host:laptop", "args": ["music"]},
              {"op": "rm-set", "target": "set:music", "args": []},
              {"op": "rm-set", "target": "set:shell", "args": []}]
    code, doc = batch(monkeypatch, unmake, "--yes")
    assert code == 0, doc
    assert not (repo / "sets/music.toml").exists() and not (repo / "sets/shell.toml").exists()


def test_edits_that_cancel_out_write_nothing(repo, monkeypatch):  # noqa: F811
    edits = [{"op": "new-set", "target": "set:tmp", "args": ["x"]},
             {"op": "attach", "target": "host:laptop", "args": ["tmp"]},
             {"op": "detach", "target": "host:laptop", "args": ["tmp"]},
             {"op": "rm-set", "target": "set:tmp", "args": []}]
    code, doc = batch(monkeypatch, edits, "--yes")
    assert code == 0 and doc["files"] == [] and not doc["written"] and not (repo / "sets/tmp.toml").exists()
    assert doc["statuses"] == ["changed"] * 4 and len(doc["ops"]) == 4


def test_twice_is_once_with_idempotent(repo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(graph, "load", on_disk(DOC, repo))
    edits = [{"op": "new-set", "target": "set:music", "args": ["Music."]},
             {"op": "describe", "target": "set:base", "args": ["The basics."]},
             {"op": "attach", "target": "set:music", "args": ["tui"]},
             {"op": "attach", "target": "host:laptop", "args": ["music"]},
             {"op": "rm-set", "target": "set:old", "args": []}]
    code, doc = batch(monkeypatch, edits, "--idempotent", "--yes")
    assert code == 0 and doc["statuses"] == ["changed"] * 5, doc
    once = {p.relative_to(repo).as_posix(): p.read_bytes() for p in repo.rglob("*.toml")}
    code, doc = batch(monkeypatch, edits, "--idempotent", "--yes")
    assert code == 0 and doc["statuses"] == ["already", "already", "already", "already", "already"], doc
    assert doc["files"] == [] and {p.relative_to(repo).as_posix(): p.read_bytes() for p in repo.rglob("*.toml")} == once
    code, doc = batch(monkeypatch, edits)  # without the flag, a repeat is a stale picture
    assert code == 2 and (doc["error"]["code"], doc["error"]["index"]) == ("graph_noop", 0)
    # a description changed since is not "already": new-set does not overwrite it
    code, doc = batch(monkeypatch, [{"op": "describe", "target": "set:music", "args": ["Other."]}] + edits[:1],
                      "--idempotent")
    assert code == 2 and (doc["error"]["code"], doc["error"]["index"]) == ("graph_set_exists", 1)


# --- spec: take and untake on repo-roles ---------------------------------------------

def test_take_and_untake(roles_repo):
    code, doc = as_json("spec", "untake", "host:laptop", "watch", "server", "--yes")
    assert code == 0, doc
    assert '[take]\nwatch = "viewer"\n' in (roles_repo / "hosts/laptop/host.toml").read_text()
    assert doc["warnings"] == [] or doc["warnings"][0]["code"] == "graph_wide_effect"
    code, doc = as_json("spec", "untake", "host:desktop", "watch", "viewer", "--yes")
    assert code == 0 and "take" not in (roles_repo / "hosts/desktop/host.toml").read_text()
    code, doc = as_json("spec", "take", "host:media-box", "watch", "server", "--yes")
    assert code == 0 and (roles_repo / "hosts/media-box/host.toml").read_text().endswith('\n[take]\nwatch = "server"\n')
    assert doc["ops"] == [op("take", "host:media-box", "watch", "server")]
    code, doc = as_json("spec", "take", "host:media-box", "watch", "viewer", "--yes")
    assert '[take]\nwatch = ["server", "viewer"]\n' in (roles_repo / "hosts/media-box/host.toml").read_text()
    assert as_json("spec", "take", "host:media-box", "watch", "viewer")[1]["error"]["code"] == "graph_noop"
    assert as_json("spec", "take", "host:media-box", "watch", "viewer", "--idempotent")[1]["status"] == "already"
    assert as_json("spec", "untake", "host:desktop", "watch", "server", "--idempotent")[1]["status"] == "already"


@pytest.mark.parametrize("argv, code", [
    (["take", "host:media-box", "nope", "server"], "graph_unknown_set"),
    (["take", "host:media-box", "watch", "boss"], "graph_unknown_role"),
    (["take", "user:alice", "watch", "server"], "graph_bad_target"),
    (["take", "set:watch", "watch", "server"], "graph_bad_target"),
    (["take", "host:nowhere", "watch", "server"], "graph_unknown_host"),
    (["take", "host:nas", "party", "server"], "graph_from_nix"),  # Nix takes it for nas already
    (["untake", "host:nas", "party", "server"], "graph_from_nix"),  # only Nix takes it
    (["describe", "set:party", "x"], "graph_from_nix"),  # Nix gives party's description
    (["rm-set", "set:party"], "graph_from_nix"),  # a set the Nix spec defines
    (["untake", "host:media-box", "gone", "whatever"], "graph_noop"),  # no names checked: cleans up
])
def test_take_refuses(roles_repo, argv, code):
    got, doc = as_json("spec", *argv)
    assert got == 2 and doc["error"]["code"] == code, doc


def test_take_needs_a_tree_that_reaches_the_part(roles_repo, monkeypatch):
    write(roles_repo, "hosts/media-box/host.toml", "users = []\n")
    code, doc = as_json("spec", "take", "host:media-box", "watch", "viewer")
    assert code == 0  # the graph is the fixture's (media-box uses watch): what the batch sees decides
    edits = [{"op": "detach", "target": "host:media-box", "args": ["watch"]},
             {"op": "take", "target": "host:media-box", "args": ["watch", "viewer"]}]
    write(roles_repo, "hosts/media-box/host.toml", 'users = []\nuse = ["watch"]\n')
    code, doc = batch(monkeypatch, edits)
    assert code == 2 and (doc["error"]["code"], doc["error"]["index"]) == ("graph_role_unreached", 1)
    code, doc = batch(monkeypatch, [{"op": "off", "target": "host:media-box", "args": ["watch/viewer"]}, edits[1]])
    assert code == 2 and doc["error"]["code"] == "graph_role_unreached"
    # attach first, in the same batch: then it is reached
    code, doc = batch(monkeypatch, [edits[0], {"op": "attach", "target": "host:media-box", "args": ["watch"]}, edits[1]])
    assert code == 0, doc


def test_rm_set_of_a_set_with_roles_lists_its_takes(roles_repo, monkeypatch):
    code, doc = as_json("spec", "rm-set", "set:watch")
    assert code == 2 and doc["error"]["code"] == "graph_set_in_use"
    assert [(u["file"], u["key"]) for u in doc["error"]["used_in"]] == [
        ("hosts/desktop/host.toml", "take"), ("hosts/desktop/host.toml", "use"),
        ("hosts/laptop/host.toml", "take"), ("hosts/laptop/host.toml", "use"), ("hosts/media-box/host.toml", "use")]
    edits = [{"op": "untake", "target": "host:desktop", "args": ["watch", "viewer"]},
             {"op": "detach", "target": "host:desktop", "args": ["watch"]},
             {"op": "untake", "target": "host:laptop", "args": ["watch", "server"]},
             {"op": "untake", "target": "host:laptop", "args": ["watch", "viewer"]},
             {"op": "detach", "target": "host:laptop", "args": ["watch"]},
             {"op": "detach", "target": "host:media-box", "args": ["watch"]},
             {"op": "rm-set", "target": "set:watch", "args": []}]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(edits)))
    code, doc = as_json("spec", "batch")
    assert code == 0 and [f["deleted"] for f in doc["files"]] == [False, False, False, True], doc


def test_the_graph_says_what_each_host_takes():
    assert ROLES["hosts"]["laptop"]["take"] == {"watch": ["server", "viewer"]}
    assert ROLES["hosts"]["desktop"]["take"] == {"watch": ["viewer"]}
    assert ROLES["hosts"]["media-box"]["take"] == {}
    assert ROLES["nix_spec"]["hosts/nas/host.toml"]["take"] == {"party": ["server"]}
    assert ROLES["nix_spec"]["sets/party.toml"]["description"] == "Watch together, from Nix."
    assert DOC["hosts"]["desktop"]["take"] == {}


# --- --base: the edit checked on a clean checkout ------------------------------------

def test_base_creates_and_deletes_in_the_main_checkout(tmp_path, monkeypatch):
    root = tmp_path / "flake"
    for f in (ROOT / "nix" / "compiler" / "tests" / "repo").rglob("*.toml"):
        write(root, f.relative_to(ROOT / "nix" / "compiler" / "tests" / "repo").as_posix(), f.read_text())
    write(root, "flake.nix", "{ outputs = _: { }; }\n")
    git(root, "init", "-q", "-b", "main")
    commit(root, "init")
    monkeypatch.setattr(graph, "load_config", lambda flake=None: Config(repo=root))
    monkeypatch.setattr(graph, "load", lambda cfg: copy.deepcopy(DOC))
    code, doc = batch(monkeypatch, [{"op": "new-set", "target": "set:music", "args": []},
                                    {"op": "rm-set", "target": "set:old", "args": []}], "--base", "HEAD", "--yes")
    assert code == 0 and doc["written"], doc
    assert (root / "sets/music.toml").read_text() == "" and not (root / "sets/old.toml").exists()
    status = git(root, "status", "--porcelain")
    assert " D sets/old.toml" in status and "A sets/music.toml" in status.replace("AM", "A ").replace(" A", "A")
    assert git(root, "worktree", "list").count("\n") == 1  # the temporary worktree is gone


# --- ops infer -----------------------------------------------------------------------

def check(path, before, after):
    d = infer.infer_file(path, None if before is None else before.encode(), None if after is None else after.encode())
    assert all(ops.from_json(o) == o for o in d["ops"])
    if d["exact"]:
        got, _ = ops.apply_all({path: before}, d["ops"])
        assert got[path] == after, (path, before, after, d)
    return d


@pytest.mark.parametrize("before, after, lines", [
    (None, "", ["new-set set:s"]),
    (None, 'description = "Tools"\n', ["new-set set:s Tools"]),
    (None, 'description = "Tools"\nuse = ["a"]\n\n[p]\nx = 1\n', ["new-set set:s Tools", "attach set:s a", "set set:s p.x 1"]),
    (None, 'use = ["a"]\ndescription = "Tools"\n', ["new-set set:s", "attach set:s a", "describe set:s Tools"]),
    ('use = ["a"]\n', None, ["rm-set set:s"]),
    ("this is [ not toml", None, ["rm-set set:s"]),
    ('description = "a"\nuse = []\n', 'description = "b"\nuse = []\n', ["describe set:s b"]),
    ('description = "a"\nuse = []\n', "use = []\n", ["describe set:s "]),
    ("use = []\n", 'use = []\ndescription = "new"\n', ["describe set:s new"]),
])
def test_infer_a_set_file(before, after, lines):
    d = check("sets/s.toml", before, after)
    assert d["exact"] and [ops._op_line(o) for o in d["ops"]] == lines, d


T = "hosts/h/host.toml"
BASE = 'users = []\nuse = ["watch"]\n\n[take]\nwatch = "viewer"\n'


@pytest.mark.parametrize("after, lines, exact", [
    (BASE.replace('"viewer"', '["viewer", "server"]'), ["take host:h watch server"], True),
    (BASE.replace('"viewer"', '"server"'), ["take host:h watch server", "untake host:h watch viewer"], True),
    (BASE.replace('\n[take]\nwatch = "viewer"\n', ""), ["untake host:h watch viewer"], True),
    (BASE + 'party = "guest"\n', ["take host:h party guest"], True),
    (BASE.replace('"viewer"', '["viewer"]'), [], False),  # the same roles, another shape: format
    (BASE.replace('"viewer"', '["server", "viewer"]'), ["take host:h watch server"], False),  # another order: format
])
def test_infer_take(after, lines, exact):
    d = check(T, BASE, after)
    assert [ops._op_line(o) for o in d["ops"]] == lines and d["exact"] is exact, d
    if not exact:
        assert d["reason"]["code"] == "format"


@pytest.mark.parametrize("path, before, after, code", [
    ("users/u/user.toml", 'use = ["a"]\n', None, "deleted"),  # only a set file is removed by an op
    ("hosts/h/host.toml", BASE, BASE.replace('"viewer"', "3"), "shape"),
    ("users/u/user.toml", "use = []\n", 'use = []\n\n[take]\nwatch = "x"\n', "frame"),  # users take no roles
    ("hosts/h/host.toml", BASE, 'description = "x"\n' + BASE, "frame"),  # a description outside a set
    ("sets/s.toml", 'description = "a"\n', 'description = ""\n', "data"),  # "" removes the key
    ("sets/s.toml", 'description = "a"\n', "description = 3\n", "shape"),
    ("sets/s.toml", None, '# by hand\ndescription = "a"\n', "format"),
])
def test_infer_what_the_set_ops_cannot_say(path, before, after, code):
    d = check(path, before, after)
    assert not d["exact"] and d["reason"]["code"] == code, d


@pytest.mark.parametrize("seed", range(40))
def test_infer_random_sequences_of_every_op(seed):
    """Whatever a sequence of ops does to a file, infer is exact or names a reason the
    SPEC allows, and never wrong: exact means replaying gives the bytes."""
    rnd = random.Random(4000 + seed)
    exact = total = 0
    for _ in range(25):
        texts = dict(FILES)
        for o in [random_op(rnd) for _ in range(rnd.randint(1, 6))]:
            try:
                texts, _ = ops.apply_all(texts, [o])
            except ops.ReplayError:
                pass
        for path in FILES:
            d = check(path, FILES[path], texts.get(path))
            total += 1
            exact += d["exact"]
            if not d["exact"]:
                assert d["reason"]["code"] in ("format", "reorder", "data", "deleted"), (path, d)
    assert exact >= 0.9 * total


@pytest.fixture
def flake(tmp_path):
    root = tmp_path / "flake"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    write(root, "flake.nix", "{ outputs = _: { }; }\n")
    for path, text in FILES.items():
        if text is not None:
            write(root, path, text)
    commit(root, "init")
    return root


def test_a_commit_with_the_inferred_set_ops_is_not_manual(flake):
    """The round trip nixctl makes, with sets made and removed and roles taken."""
    write(flake, "sets/t.toml", 'description = "new"\nuse = ["x"]\n')
    (flake / "sets/s.toml").unlink()
    write(flake, "hosts/h/host.toml", FILES["hosts/h/host.toml"].replace('s = "server"', 's = ["server", "viewer"]'))
    code, doc = as_json("--flake", str(flake), "ops", "infer")
    assert code == 0 and all(f["exact"] for f in doc["files"]), doc
    assert [ops._op_line(o) for o in doc["ops"]] == [
        "take host:h s viewer", "rm-set set:s", "new-set set:t new", "attach set:t x"]
    git(flake, "add", "-A")
    git(flake, "commit", "-q", "-m", "sets\n\n" + "\n".join(ops.trailer(o) for o in doc["ops"]))
    c = only(flake, "HEAD")
    assert c["manual"] is False and c["ops"] == doc["ops"], c
    assert c["files"] == ["hosts/h/host.toml", "sets/s.toml", "sets/t.toml"]


# --- replay --------------------------------------------------------------------------

BASE_FILES = {"hosts/h/host.toml": 'users = []\nuse = ["x"]\n', "sets/s.toml": None, "sets/old.toml": 'use = ["x"]\n'}


def classify(local, upstream=(), base=BASE_FILES):
    results, files = replay.classify(local, list(upstream), replay.text_step(dict(base)))
    return [r["status"] for r in results], results, {f["path"]: f["new"] for f in files}


def test_replay_holds_what_needs_a_held_back_new_set():
    local = [op("new-set", "set:s"), op("attach", "set:s", "tui"), op("attach", "host:h", "s"), op("attach", "host:h", "y")]
    statuses, results, files = classify(local, [op("new-set", "set:s", "theirs")])
    assert statuses == ["clash", "clash", "clash", "applied"]
    assert results[2]["clash"] == {"with": "local", "index": 0, "op": local[0]}  # it needs the set, not its file
    assert files == {"hosts/h/host.toml": 'users = []\nuse = ["x", "y"]\n'}


def test_replay_of_a_set_upstream_made_the_same_way():
    local = [op("new-set", "set:s", "Tools"), op("attach", "host:h", "s")]
    upstream_files = dict(BASE_FILES, **{"sets/s.toml": 'description = "Tools"\n'})
    statuses, _, files = classify(local, [op("new-set", "set:s", "Tools")], upstream_files)
    assert statuses == ["already", "applied"] and files == {"hosts/h/host.toml": 'users = []\nuse = ["x", "s"]\n'}


def test_replay_of_a_removal_against_an_upstream_use():
    statuses, results, files = classify([op("rm-set", "set:old")], [op("attach", "host:g", "old")])
    assert statuses == ["clash"] and files == {}
    statuses, _, files = classify([op("rm-set", "set:old")], [op("attach", "host:g", "other")])
    assert statuses == ["applied"] and files == {"sets/old.toml": None}


@pytest.mark.parametrize("o, code", [
    (op("take", "host:media-box", "watch", "boss"), "graph_unknown_role"),
    (op("take", "host:media-box", "gone", "server"), "graph_unknown_set"),
    (op("rm-set", "set:watch"), "graph_set_in_use"),
    (op("new-set", "set:watch", "Mine."), "graph_set_exists"),
    (op("describe", "set:party", "Mine."), "graph_from_nix"),
])
def test_replay_on_the_graph_reports_set_preconditions(roles_repo, o, code):
    results, files = replay.classify([o], [], replay.graph_step(ROLES, roles_repo))
    assert (results[0]["status"], results[0]["error"]["code"]) == ("precondition", code) and files == []


def test_replay_on_the_graph_holds_what_follows_a_refused_op(roles_repo):
    local = [op("rm-set", "set:watch"), op("new-set", "set:watch", "Mine."),
             op("take", "host:media-box", "watch", "viewer"), op("new-set", "set:tools")]
    results, files = replay.classify(local, [], replay.graph_step(ROLES, roles_repo))
    # new-set and take clash with the held-back rm-set (they name its set); tools goes through
    assert [r["status"] for r in results] == ["precondition", "clash", "clash", "applied"]
    assert [(f["path"], f["created"]) for f in files] == [("sets/tools.toml", True)]


# --- the scope warning ---------------------------------------------------------------

class RoleEv:
    """Evaluates repo-roles' graph with laptop no longer holding watch's server: the
    viewers (desktop, media-box) lose where it is."""

    def __init__(self):
        self.calls = []

    def read(self, path):
        f = ROLES_REPO / path
        return f.read_text() if f.exists() else None

    def evaluate(self, texts):
        self.calls.append(sorted(texts))
        doc = copy.deepcopy(ROLES)
        doc["hosts"]["laptop"]["roles"] = [r for r in doc["hosts"]["laptop"]["roles"] if r["role"] != "server"]
        doc["roles"]["watch"]["server"] = []
        for h in ("desktop", "media-box", "laptop"):
            doc["hosts"][h]["values"]["viewer"]["server"] = dict(doc["hosts"][h]["values"]["viewer"]["server"],
                                                                 value=None, defined=False)
        return doc


def test_untake_warns_when_other_machines_read_the_role():
    assert scope.narrowing("untake", "host:laptop") and not scope.narrowing("take", "host:laptop")
    assert not scope.narrowing("rm-set", "set:old") and not scope.narrowing("new-set", "set:x")
    assert not scope.narrowing("describe", "set:studio") and not scope.narrowing("untake", "set:watch")
    ev = RoleEv()
    w = scope.wide_effect(ROLES, {"op": "untake", "target": "host:laptop", "args": ["watch", "server"]}, ev)
    assert w["code"] == "graph_wide_effect" and "host:desktop" in w["affects"] and "host:laptop" in w["affects"]
    assert w["alternative"] == [] and {x["reason"] for x in w["unmatched"]} == {"unverified"}
    assert ev.calls == [["hosts/laptop/host.toml"]]  # the edit's evaluation; nothing to propose
    assert "untake" in scope.message(w)


def test_rm_set_costs_no_evaluation_for_the_warning(repo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(graph, "_git", lambda r, *argv: None)
    seen = []
    monkeypatch.setattr(scope, "wide_effect", lambda *a, **k: seen.append(a) or None)
    code, doc = as_json("spec", "rm-set", "set:old")
    assert code == 0 and doc["warnings"] == [] and seen == []


# --- discovery -----------------------------------------------------------------------

def test_commands_lists_the_spec_ops():
    code, doc = as_json("commands")
    assert code == 0 and doc["spec_ops"] == list(ops.OP_ARGS) and "commands" in doc["commands"]
    parser = cli.build_parser()
    spec = parser._subparsers._group_actions[0].choices["spec"]
    names = list(spec._subparsers._group_actions[0].choices)
    assert names[:13] == list(ops.OP_ARGS) and names[13:] == ["batch", "replay"]


def test_text_output_of_a_deletion(repo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(graph, "_git", lambda r, *argv: None)
    code, out = ariadne("spec", "rm-set", "set:old", "--yes")
    assert code == 0 and "+++ /dev/null" in out and "Deleted: sets/old.toml" in out


# --- with nix and git, end to end ----------------------------------------------------

FLAKE = '''{
  inputs.ariadne.url = "path:ROOT";
  outputs = { ariadne, ... }:
    let c = ariadne.lib.compiler { lib = ariadne.inputs.nixpkgs.lib; root = ./.; namespace = "t"; language = "en";
                                   primitives = [ ./modules/beacon ./modules/viewer ]; spec = null; };
    in { ariadne.graph = c.graph [ "desktop" "laptop" "media-box" ]; };
}
'''
needs_nix = pytest.mark.skipif(__import__("shutil").which("nix") is None or __import__("shutil").which("git") is None,
                               reason="needs nix and git")


@needs_nix
def test_sets_and_roles_against_the_compiler(tmp_path, monkeypatch):
    import shutil
    import tempfile
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(tmp))
    monkeypatch.setattr(tempfile, "tempdir", None)
    root = tmp_path / "flake"
    shutil.copytree(ROLES_REPO, root, ignore=shutil.ignore_patterns("spec.nix"))
    (root / "flake.nix").write_text(FLAKE.replace("ROOT", str(ROOT)))
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "start")

    def run(*argv, stdin=None):
        if stdin is not None:
            monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(stdin)))
        code, out = ariadne("--flake", str(root), *argv, "--json")
        return code, json.loads(out)

    # a new collection, wired to a primitive and a machine in one batch
    code, doc = run("spec", "batch", "--yes", stdin=[
        {"op": "new-set", "target": "set:cinema", "args": ["Films together."]},
        {"op": "attach", "target": "set:cinema", "args": ["viewer"]},
        {"op": "attach", "target": "host:media-box", "args": ["cinema"]}])
    assert code == 0 and doc["written"] and not doc["reverted"], doc
    code, g = run("graph")
    assert g["sets"]["cinema"]["description"] == "Films together."
    assert any(s["name"] == "cinema" for s in g["hosts"]["media-box"]["sets"])
    # a second holder of a single role: the compiler refuses it, and the edit is undone
    code, doc = run("spec", "take", "host:media-box", "watch", "server", "--yes")
    assert code == 1 and doc["reverted"] and {e["host"] for e in doc["new_errors"]} >= {"media-box"}
    # moving the server is one batch; releasing it alone warns (the viewers read it)
    code, doc = run("spec", "batch", "--yes", stdin=[
        {"op": "untake", "target": "host:laptop", "args": ["watch", "server"]},
        {"op": "take", "target": "host:media-box", "args": ["watch", "server"]}])
    assert code == 0 and doc["written"], doc
    assert doc["warnings"][0]["index"] == 0 and "host:desktop" in doc["warnings"][0]["affects"]
    code, g = run("graph")
    assert g["roles"]["watch"]["server"] == ["media-box"] and g["hosts"]["media-box"]["take"] == {"watch": ["server"]}
    # deleting: refused while used, then freed and deleted in one batch
    code, doc = run("spec", "rm-set", "set:cinema")
    assert code == 2 and doc["error"]["used_in"] == [{"file": "hosts/media-box/host.toml", "key": "use", "name": "cinema"}]
    code, doc = run("spec", "batch", "--yes", stdin=[
        {"op": "detach", "target": "host:media-box", "args": ["cinema"]},
        {"op": "rm-set", "target": "set:cinema", "args": []}])
    assert code == 0 and doc["written"] and not (root / "sets/cinema.toml").exists(), doc
    code, g = run("graph")
    assert "cinema" not in g["sets"] and all(h["ok"] for h in g["hosts"].values())
    # and what was done by hand is inferred back as these ops, exactly
    code, doc = run("ops", "infer")
    assert all(f["exact"] for f in doc["files"]), doc
    assert [ops._op_line(o) for o in doc["ops"]] == ["untake host:laptop watch server", "take host:media-box watch server"]
    assert git(root, "worktree", "list", "--porcelain").count("worktree ") == 1
