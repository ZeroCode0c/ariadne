"""Map slots (an attribute set, `attrsOf …`): `set P.S.KEY VALUE` and `unset P.S.KEY`
edit one key, `set P.S {…}` replaces the whole map (SPEC §1.4, §1.5, §1.6).

- tomledit: a `[P.S]` subtable (made right after `[P]`, a key per line, comments kept)
  and inline tables (`{ key = "value" }`, rewritten on their line).
- The file step keeps the form the file uses; the last key removed removes the slot.
- Commutation per key; a whole map against one of its keys clashes. Properties over
  random edits of a map in both forms.
- `spec` on the fixture repo with a map slot added to its graph; `ops infer` per key;
  and, with nix, a throwaway flake whose primitive has an `attrsOf str` slot.
"""

import copy
import io
import itertools
import json
import random
import shutil
import tomllib

import pytest

from conftest import ROOT
from ariadne import graph, infer, ops, scope, tomledit
from ariadne.core import Config
from test_graph_cli import DOC, as_json, ariadne, repo  # noqa: F401  (repo is a fixture)
from test_ops_git import git, write


def op(name, target, *args):
    return ops.canonical(name, target, list(args))


U = "user:alice"
SUB = '[tui]\ntheme = "dark"  # mine\n\n[tui.apps]\nkitty = "pywal"  # by hand\nfoot = "warm"\n\n[engine]\naccess = true\n'
INLINE = '[tui]\ntheme = "dark"\napps = { kitty = "pywal", foot = "warm" }  # kept\n\n[engine]\naccess = true\n'
NONE = '[tui]\ntheme = "dark"  # mine\n\n[engine]\naccess = true\n'


# --- tomledit ------------------------------------------------------------------------

def test_a_subtable_goes_right_after_its_table_and_keeps_comments():
    got = tomledit.edit(NONE, "tui.apps", "kitty", "pywal")
    assert got == '[tui]\ntheme = "dark"  # mine\n\n[tui.apps]\nkitty = "pywal"\n\n[engine]\naccess = true\n'
    got = tomledit.edit(SUB, "tui.apps", "kitty", "wal")
    assert got == SUB.replace('kitty = "pywal"  # by hand', 'kitty = "wal"  # by hand')
    got = tomledit.edit(SUB, "tui.apps", "foot", None, remove=True)
    assert got == SUB.replace('foot = "warm"\n', "")
    got = tomledit.edit(got, "tui.apps", "kitty", None, remove=True)  # the last key: the header goes
    assert got == NONE
    assert tomledit.edit("users = []\n", "tui.apps", "k", "v") == 'users = []\n\n[tui.apps]\nk = "v"\n'
    assert tomledit.tables(SUB) == {"tui", "tui.apps", "engine"}


def test_inline_tables_and_dropping_a_subtable():
    assert tomledit.format_value({"a": "x", "b c": 1, "d": {"e": [True]}}) == '{ a = "x", "b c" = 1, d = { e = [true] } }'
    assert tomledit.format_value({}) == "{}"
    got = tomledit.edit(INLINE, "tui", "apps", {"kitty": "wal"})
    assert got == INLINE.replace('{ kitty = "pywal", foot = "warm" }', '{ kitty = "wal" }')
    assert tomledit.drop_table(SUB, "tui.apps") == NONE
    assert tomledit.has_key(INLINE, "tui", "apps") and not tomledit.has_key(SUB, "tui", "apps")
    with pytest.raises(tomledit.TomlEditError):
        tomledit.edit(SUB, "tui.apps.x", "k", "v")  # three levels: not this editor's
    with pytest.raises(tomledit.TomlEditError):
        tomledit.edit('[tui]\napps.kitty = "x"\n', "tui.apps", "foot", "y")  # a dotted key: refused, not guessed


# --- the file step -------------------------------------------------------------------

P = "users/alice/user.toml"


@pytest.mark.parametrize("text, o, want, status", [
    (NONE, op("set", U, "tui.apps.kitty", "pywal"), NONE.replace('\n\n[engine]', '\n\n[tui.apps]\nkitty = "pywal"\n\n[engine]'), "applied"),
    (SUB, op("set", U, "tui.apps.kitty", "pywal"), SUB, "already"),
    (SUB, op("set", U, "tui.apps.zsh", "x"), SUB.replace('foot = "warm"\n', 'foot = "warm"\nzsh = "x"\n'), "applied"),
    (SUB, op("unset", U, "tui.apps.nope"), SUB, "already"),
    (INLINE, op("set", U, "tui.apps.zsh", "x"), INLINE.replace('"warm" }', '"warm", zsh = "x" }'), "applied"),
    (INLINE, op("unset", U, "tui.apps.kitty"), INLINE.replace('kitty = "pywal", ', ""), "applied"),
    ('[tui]\napps = { kitty = "x" }\n', op("unset", U, "tui.apps.kitty"), "", "applied"),  # the slot goes, and [tui]
    (SUB, op("set", U, "tui.apps", '{ zsh = "x" }'), NONE.replace('# mine\n', '# mine\napps = { zsh = "x" }\n'), "applied"),
    (SUB, op("set", U, "tui.apps", '{ kitty = "pywal", foot = "warm" }'), SUB, "already"),  # left in its form
    (SUB, op("unset", U, "tui.apps"), NONE, "applied"),
    (INLINE, op("unset", U, "tui.apps"), INLINE.replace('apps = { kitty = "pywal", foot = "warm" }  # kept\n', ""), "applied"),
    (None, op("set", "set:s", "tui.apps.kitty", "1"), "[tui.apps]\nkitty = 1\n", "applied"),
])
def test_apply(text, o, want, status):
    assert ops.apply(text, o) == (want, status)


def test_apply_refuses_what_is_not_a_map():
    with pytest.raises(ops.OpError) as e:
        ops.apply('[tui]\napps = "x"\n', op("set", U, "tui.apps.k", "v"))
    assert e.value.code == "ops_not_a_table"
    with pytest.raises(ops.OpError) as e:
        ops.apply('[tui]\napps.kitty = "x"\n', op("set", U, "tui.apps.foot", "y"))
    assert e.value.code == "ops_cannot_edit"


# --- commutation and properties ------------------------------------------------------

@pytest.mark.parametrize("a, b, result", [
    (op("set", U, "tui.apps.a", "1"), op("set", U, "tui.apps.b", "2"), "independent"),
    (op("set", U, "tui.apps.a", "1"), op("unset", U, "tui.apps.b"), "independent"),
    (op("set", U, "tui.apps.a", "1"), op("set", U, "tui.apps.a", "1"), "same"),
    (op("unset", U, "tui.apps.a"), op("unset", U, "tui.apps.a"), "same"),
    (op("set", U, "tui.apps.a", "1"), op("set", U, "tui.apps.a", "2"), "clash"),
    (op("set", U, "tui.apps.a", "1"), op("unset", U, "tui.apps.a"), "clash"),
    (op("set", U, "tui.apps", "{}"), op("set", U, "tui.apps.a", "1"), "clash"),  # a whole map and a key
    (op("unset", U, "tui.apps"), op("unset", U, "tui.apps.a"), "clash"),
    (op("set", U, "tui.app", "1"), op("set", U, "tui.apps.a", "1"), "independent"),  # another slot
    (op("set", U, "tui.apps.a", "1"), op("set", "user:alice@desktop", "tui.apps.a", "2"), "independent"),
])
def test_commutation(a, b, result):
    assert ops.commutes(a, b) == result and ops.commutes(b, a) == result


KEYS = ["a", "b", "c"]
STARTS = {"sub": '[tui]\ntheme = "dark"\n\n[tui.apps]\na = "1"\nb = "2"\n',
          "inline": '[tui]\ntheme = "dark"\napps = { a = "1", b = "2" }\n',
          "none": '[tui]\ntheme = "dark"\n', "absent": None}


def random_map_op(rnd):
    r = rnd.random()
    if r < 0.1:
        return op("set", U, "tui.apps", rnd.choice(['{ a = "9" }', "{}"]))
    if r < 0.15:
        return op("unset", U, "tui.apps")
    if r < 0.2:
        return op("set", U, "tui.theme", '"light"')
    k = rnd.choice(KEYS)
    return op("unset", U, f"tui.apps.{k}") if rnd.random() < 0.4 else op("set", U, f"tui.apps.{k}", rnd.choice(['"1"', '"5"']))


def data(texts):
    return {p: (None if v is None else tomledit._norm(tomllib.loads(v))) for p, v in texts.items()}


@pytest.mark.parametrize("start", list(STARTS))
@pytest.mark.parametrize("seed", range(15))
def test_non_clashing_map_edits_give_the_same_data_in_any_order(start, seed):
    rnd = random.Random(seed)
    files = {P: STARTS[start]}
    for _ in range(15):
        seq = []
        for _ in range(20):
            o = random_map_op(rnd)
            if all(ops.commutes(o, c) == "independent" for c in seq):
                seq.append(o)
            if len(seq) == 4:
                break
        first, st = ops.apply_all(files, seq)
        for perm in itertools.permutations(range(len(seq))):
            got, st2 = ops.apply_all(files, [seq[i] for i in perm])
            assert data(got) == data(first), (start, seq, perm)
            assert [st2[perm.index(i)] for i in range(len(seq))] == st, (start, seq, perm)  # statuses kept


@pytest.mark.parametrize("start", list(STARTS))
def test_same_map_edits_have_one_effect(start):
    rnd = random.Random(1)
    for _ in range(300):
        a = random_map_op(rnd)
        once, _ = ops.apply_all({P: STARTS[start]}, [a])
        twice, st = ops.apply_all({P: STARTS[start]}, [a, dict(a)])
        assert twice == once and st[1] == "already", (start, a)


# --- spec on the fixture repo, with a map slot ---------------------------------------

def with_map(doc):
    doc = copy.deepcopy(doc)
    tui = next(p for p in doc["catalog"] if p["name"] == "tui")
    tui["slots"]["apps"] = {"scope": "user", "type": "attribute set of string", "merge": "single",
                            "required": False, "default": {}, "description": "Per application."}
    return doc


@pytest.fixture
def mrepo(repo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(graph, "load", lambda cfg: with_map(DOC))
    return repo


def test_spec_sets_and_unsets_one_key(mrepo):
    code, doc = as_json("spec", "set", "user:alice", "tui.apps.terminal", "warm", "--yes")
    assert code == 0, doc
    text = (mrepo / "users/alice/user.toml").read_text()
    assert text == 'use = ["studio"]\n\n[tui.apps]\nterminal = "warm"\n'
    assert doc["ops"] == [op("set", "user:alice", "tui.apps.terminal", '"warm"')]
    code, doc = as_json("spec", "set", "user:alice", "tui.apps.kitty", "pywal", "--yes")
    assert (mrepo / "users/alice/user.toml").read_text() == text + 'kitty = "pywal"\n'
    assert as_json("spec", "set", "user:alice", "tui.apps.kitty", "pywal", "--idempotent")[1]["status"] == "already"
    assert as_json("spec", "unset", "user:alice", "tui.apps.nope")[1]["error"]["code"] == "graph_noop"
    code, doc = as_json("spec", "unset", "user:alice", "tui.apps.kitty", "--yes")
    code, doc = as_json("spec", "unset", "user:alice", "tui.apps.terminal", "--yes")
    assert code == 0 and (mrepo / "users/alice/user.toml").read_text() == 'use = ["studio"]\n'
    # the whole map, inline
    code, doc = as_json("spec", "set", "user:alice", "tui.apps", '{ a = "x" }', "--yes")
    assert code == 0 and '[tui]\napps = { a = "x" }\n' in (mrepo / "users/alice/user.toml").read_text()


@pytest.mark.parametrize("argv, code", [
    (["set", "user:alice", "tui.theme.x", "1"], "graph_not_a_map"),
    (["set", "user:alice", "tui.nope.x", "1"], "graph_unknown_slot"),
    (["set", "host:desktop", "tui.apps.x", "1"], "graph_wrong_scope"),
    (["add", "user:alice", "tui.apps.x", "1"], "graph_unknown_slot"),
])
def test_spec_refuses(mrepo, argv, code):
    got, doc = as_json("spec", *argv)
    assert got == 2 and doc["error"]["code"] == code, doc


def test_a_map_the_nix_spec_gives_is_refused(mrepo, monkeypatch):
    doc = with_map(DOC)
    doc["nix_spec"] = {"users/alice/user.toml": {"attr": "users.alice", "path": "spec.nix", "line": 1, "use": [],
                                                 "off": [], "values": {"tui": {"apps": {"kitty": "x"}}}}}
    monkeypatch.setattr(graph, "load", lambda cfg: copy.deepcopy(doc))
    assert as_json("spec", "set", "user:alice", "tui.apps.foot", "y")[1]["error"]["code"] == "graph_from_nix"
    assert as_json("spec", "unset", "user:alice", "tui.apps.kitty")[1]["error"]["code"] == "graph_from_nix"


def test_a_batch_edits_keys_of_one_map(mrepo, monkeypatch):
    edits = [{"op": "set", "target": "user:alice", "args": ["tui.apps.a", "x"]},
             {"op": "set", "target": "user:alice", "args": ["tui.apps.b", "y"]},
             {"op": "unset", "target": "user:alice", "args": ["tui.apps.a"]}]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(edits)))
    code, doc = as_json("spec", "batch", "--yes")
    assert code == 0 and (mrepo / "users/alice/user.toml").read_text() == 'use = ["studio"]\n\n[tui.apps]\nb = "y"\n'


def test_the_scope_alternative_of_a_key_sets_the_whole_map():
    before = with_map(DOC)
    wide = {"op": "unset", "target": "set:studio", "args": ["tui.apps.kitty"]}
    after = copy.deepcopy(before)
    changes = {"user:alice@laptop": {"values": [{"slot": "tui.apps", "from": {"kitty": "x"}, "to": {}}]}}
    after["hosts"]["laptop"]["user_values"]["alice"]["values"]["tui"] = {"apps": {"value": {}, "defined": True, "layers": []}}
    ops_, reason = scope._propose(before, after, wide, "user:alice@laptop", ["user:alice@laptop"], changes)
    assert reason is None and ops_ == [{"op": "set", "target": "user:alice@laptop", "args": ["tui.apps", "{}"]}]


# --- ops infer -----------------------------------------------------------------------

def check(before, after):
    d = infer.infer_file(P, None if before is None else before.encode(), None if after is None else after.encode())
    if d["exact"]:
        assert ops.apply_all({P: before}, d["ops"])[0][P] == after, d
    return d


@pytest.mark.parametrize("before, after, lines, exact", [
    (SUB, SUB.replace('foot = "warm"\n', 'foot = "warm"\nzsh = "x"\n'), ['set user:alice tui.apps.zsh "x"'], True),
    (SUB, SUB.replace('foot = "warm"\n', ""), ["unset user:alice tui.apps.foot"], True),
    (SUB, NONE, ["unset user:alice tui.apps"], True),
    (NONE, NONE.replace('\n\n[engine]', '\n\n[tui.apps]\nkitty = "pywal"\n\n[engine]'), ['set user:alice tui.apps.kitty "pywal"'], True),
    (INLINE, INLINE.replace('"warm" }', '"wal" }'), ['set user:alice tui.apps.foot "wal"'], True),
    (NONE, NONE.replace('# mine\n', '# mine\napps = { a = "x" }\n'), ['set user:alice tui.apps { a = "x" }'], True),
    (SUB, SUB.replace('kitty = "pywal"  # by hand\nfoot = "warm"\n', 'foot = "warm"\nkitty = "pywal"\n'), [], False),
])
def test_infer_per_key(before, after, lines, exact):
    d = check(before, after)
    assert [ops._op_line(o) for o in d["ops"]] == lines and d["exact"] is exact, d
    if not exact:
        assert d["reason"]["code"] == "format"


@pytest.mark.parametrize("seed", range(30))
def test_infer_random_map_edits(seed):
    rnd = random.Random(300 + seed)
    for start in STARTS:
        texts = {P: STARTS[start]}
        for o in [random_map_op(rnd) for _ in range(rnd.randint(1, 6))]:
            texts, _ = ops.apply_all(texts, [o])
        d = check(STARTS[start], texts[P])
        assert d["exact"] or d["reason"]["code"] in ("format", "data"), (start, d)


# --- with nix, a primitive with an attrsOf slot --------------------------------------

FLAKE = '''{
  inputs.ariadne.url = "path:ROOT";
  outputs = { ariadne, ... }:
    let c = ariadne.lib.compiler { lib = ariadne.inputs.nixpkgs.lib; root = ./.; namespace = "t"; language = "en";
                                   primitives = [ ./modules/palette ]; spec = null; };
    in { ariadne.graph = c.graph [ "desktop" ]; };
}
'''
PALETTE = '''{ lib }:
{
  name = "palette";
  kind = "setting";
  description = "Colours, with per-application overrides.";
  slots.apps = { scope = "user"; type = lib.types.attrsOf lib.types.str; default = { }; description = "Per application."; };
}
'''


@pytest.mark.skipif(shutil.which("nix") is None or shutil.which("git") is None, reason="needs nix and git")
def test_map_keys_against_the_compiler(tmp_path, monkeypatch):
    import tempfile
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(tmp))
    monkeypatch.setattr(tempfile, "tempdir", None)
    root = tmp_path / "flake"
    write(root, "flake.nix", FLAKE.replace("ROOT", str(ROOT)))
    write(root, "modules/palette/default.nix", PALETTE)
    write(root, "modules/palette/home.nix", "{ ... }: { }\n")
    write(root, "hosts/desktop/host.toml", 'users = ["alice"]\nuse = ["palette"]\n')
    write(root, "users/alice/user.toml", '# alice\n[palette]\n# overrides\n')
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "start")

    def run(*argv):
        code, out = ariadne("--flake", str(root), *argv, "--json")
        return code, json.loads(out)

    code, doc = run("graph", "desktop", "palette")
    assert code == 0 and doc["primitive"]["slots"]["apps"]["type"] == "attribute set of string", doc
    code, doc = run("spec", "set", "user:alice", "palette.apps.terminal", "warm", "--yes")
    assert code == 0 and doc["written"], doc
    code, doc = run("spec", "set", "user:alice", "palette.apps.kitty", "pywal", "--yes")
    assert code == 0 and doc["written"], doc
    code, doc = run("explain", "desktop", "palette.apps")
    assert doc["value"] == {"terminal": "warm", "kitty": "pywal"}
    assert (root / "users/alice/user.toml").read_text() == (
        '# alice\n[palette]\n# overrides\n\n[palette.apps]\nterminal = "warm"\nkitty = "pywal"\n')
    code, doc = run("spec", "unset", "user:alice", "palette.apps.kitty", "--yes")
    code, doc = run("explain", "desktop", "palette.apps")
    assert doc["value"] == {"terminal": "warm"}
    code, doc = run("ops", "infer")
    assert [ops._op_line(o) for o in doc["ops"]] == ['set user:alice palette.apps.terminal "warm"']
    assert all(f["exact"] for f in doc["files"])
