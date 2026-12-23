"""`ariadne ops infer` (SPEC §1.6, "Inferring ops"): the ops of a change that carries
no trailers. Properties over random op sequences on the files of test_ops_props (the
inferred ops, replayed with ops.apply, give the same bytes whenever they are called
exact), hand edits, and the Git side on throwaway repositories.
"""

import random
import subprocess
import tomllib

import pytest

from ariadne import infer, ops
from test_ops_git import commit, git, only, write  # noqa: F401
from test_graph_cli import as_json, ariadne
from test_ops_props import FILES, random_op

HOST = FILES["hosts/h/host.toml"]


def b(text):
    return None if text is None else text.encode("utf-8")


def run_ops(texts, seq):
    """Apply what applies of `seq` (an op that cannot apply is skipped)."""
    for o in seq:
        try:
            texts, _ = ops.apply_all(texts, [o])
        except ops.ReplayError:
            pass
    return texts


def replay(path, before, found):
    out, _ = ops.apply_all({path: before}, found)
    return out.get(path)


def check(path, before, after):
    """infer_file's promises, whatever the case: an exact file's ops give `after` byte for
    byte; `format` means the same data, other bytes; ops are canonical."""
    d = infer.infer_file(path, b(before), b(after))
    assert d["file"] == path and all(ops.from_json(o) == o for o in d["ops"])
    assert d["exact"] == (d["reason"] is None)
    if d["exact"]:
        assert replay(path, before, d["ops"]) == after, (path, before, after, d)
    elif d["reason"]["code"] == "format":
        assert tomllib.loads(replay(path, before, d["ops"])) == tomllib.loads(after)
    return d


# --- properties ----------------------------------------------------------------------

@pytest.mark.parametrize("seed", range(60))
def test_one_op_is_inferred_exactly(seed):
    rnd = random.Random(seed)
    for _ in range(40):
        o = random_op(rnd)
        path = ops.target_file(o["target"])
        try:
            after, statuses = ops.apply_all(FILES, [o])
        except ops.ReplayError:
            continue
        d = check(path, FILES[path], after.get(path))
        if after.get(path) == FILES[path]:
            assert d["ops"] == [] and d["exact"]
            continue
        assert d["exact"], (o, d)
        # the same effect: either the op itself or (a whole list `set`) its items
        if o["op"] != "set":
            assert d["ops"] == [o], (o, d)


@pytest.mark.parametrize("seed", range(60))
def test_random_sequences_replay_byte_for_byte(seed):
    """Most sequences are exact; the rest are the cases the SPEC names (a list moved, a
    table emptied and made again elsewhere, a new file emptied again), and never wrong."""
    rnd = random.Random(500 + seed)
    exact = total = 0
    for _ in range(20):
        seq = [random_op(rnd) for _ in range(rnd.randint(1, 8))]
        after = run_ops(dict(FILES), seq)
        for path in FILES:
            d = check(path, FILES[path], after.get(path))
            total += 1
            exact += d["exact"]
            if not d["exact"]:  # `data`: a file made and emptied again, which no op creates
                allowed = ("format", "reorder") + (("data",) if FILES[path] is None and after[path] == "" else ())
                assert d["reason"]["code"] in allowed, (seq, path, d)
    assert exact >= 0.95 * total


def test_an_unchanged_file_has_no_ops():
    for path, text in FILES.items():
        assert infer.infer_file(path, b(text), b(text)) == {"file": path, "ops": [], "exact": True, "reason": None}


def test_the_order_of_the_ops():
    after = (HOST.replace('use = ["s1", "x"]', 'use = ["x", "z"]').replace('off = ["y"]\n', '')
             .replace("a = 1", "a = 2").replace('l = ["one", "two"]', 'l = ["two", "three"]')
             .replace('m = ["k"]', 'w = "new"'))
    d = check("hosts/h/host.toml", HOST, after)
    assert d["exact"] and [ops._op_line(o) for o in d["ops"]] == [
        "attach host:h z", "detach host:h s1", "on host:h y",
        "set host:h p.a 2", "add host:h p.l three", "remove host:h p.l one",
        'set host:h q.w "new"', "unset host:h q.m"]


def test_a_list_slot_prefers_items_and_falls_back_to_set():
    d = check("hosts/h/host.toml", HOST, HOST.replace('["one", "two"]', '["one", "mid", "two"]'))
    assert d["exact"] and [ops._op_line(o) for o in d["ops"]] == ['set host:h p.l ["one", "mid", "two"]']
    d = check("hosts/h/host.toml", HOST, HOST.replace('["one", "two"]', '[1, 2]'))
    assert d["exact"] and d["ops"][0]["args"] == ["p.l", "[1, 2]"]
    d = check("hosts/h/host.toml", HOST, HOST.replace("a = 1", "a = 1.0"))  # 1 is not 1.0
    assert d["exact"] and d["ops"][0]["args"] == ["p.a", "1.0"]


MULTI = 'users = ["u"]\nuse = [\n  "s1",  # first\n  "x",\n]\n\n[p]\nl = [\n  "one",\n  "two"\n]\n'


def test_attaching_and_detaching_keep_a_multi_line_list():
    """An item edit of a list written one item per line keeps that layout, so attaching
    then detaching a name gives the file back byte for byte (SPEC §1.5)."""
    path = "hosts/h/host.toml"
    seq = [ops.canonical("attach", "host:h", ["z"]), ops.canonical("add", "host:h", ["p.l", "three"])]
    texts, _ = ops.apply_all({path: MULTI}, seq)
    assert texts[path] == MULTI.replace('  "x",\n', '  "x",\n  "z",\n').replace('  "two"\n', '  "two",\n  "three"\n')
    back, _ = ops.apply_all(texts, [ops.canonical("detach", "host:h", ["z"]), ops.canonical("remove", "host:h", ["p.l", "three"])])
    assert back[path] == MULTI


@pytest.mark.parametrize("after, lines", [
    (MULTI.replace('  "x",\n', '  "x",\n  "z",\n'), ["attach host:h z"]),
    (MULTI.replace('  "s1",  # first\n', ""), ["detach host:h s1"]),
    (MULTI.replace('  "two"\n', '  "two",\n  "three"\n'), ["add host:h p.l three"]),
])
def test_item_edits_of_a_multi_line_list_are_inferred_exactly(after, lines):
    d = check("hosts/h/host.toml", MULTI, after)
    assert d["exact"] and [ops._op_line(o) for o in d["ops"]] == lines, d


@pytest.mark.parametrize("after,code", [
    (HOST.replace('["one", "two"]', '["two", "one"]'), "reorder"),
    (HOST.replace('use = ["s1", "x"]', 'use = ["x", "s1"]'), "reorder"),
    (HOST.replace('off = ["y"]', 'off = ["z", "y"]'), "reorder"),
    (HOST.replace("# a host", "# the host"), "format"),
    (HOST.replace("a = 1  # a scalar", "a = 2  # two"), "format"),
    (HOST.replace("a = 1", "a  =  2"), "format"),
    (HOST.replace('users = ["u"]', 'users = ["u", "v"]'), "frame"),
    (HOST + "\n[take]\nwatch = 3\n", "shape"),  # a take that is no role nor list of roles
    ("stray = 1\n" + HOST, "shape"),  # a top-level key that is neither frame nor table
    (HOST.replace('m = ["k"]', "m = { a = 1979-05-27 }"), "shape"),
    (HOST.replace('m = ["k"]', "m = 1979-05-27"), "shape"),
    (HOST.replace('m = ["k"]', '"m x" = 1'), "shape"),  # a quoted key
    (HOST.replace('m = ["k"]', "m.a = 1"), "format"),  # a dotted key: the same map, written inline
    (HOST.replace('use = ["s1", "x"]', 'use = "s1"'), "shape"),
    (HOST.replace('use = ["s1", "x"]  # what it uses', "use = []"), "data"),
    (HOST.replace('m = ["k"]', "m = [\n  \"k\",\n  \"j\",\n]"), "format"),
    ("not = [toml", "bad_file"),
])
def test_what_ops_cannot_say(after, code):
    d = check("hosts/h/host.toml", HOST, after)
    assert not d["exact"] and d["reason"]["code"] == code and d["reason"]["message"], d


def test_new_and_deleted_files():
    d = check("users/u/on/h.toml", None, 'use = ["x"]\n\n[p]\nl = ["a"]\n')
    assert d["exact"] and [ops._op_line(o) for o in d["ops"]] == ["attach user:u@h x", "add user:u@h p.l a"]
    d = check("users/u/on/h.toml", None, "# by hand\nuse = [\"x\"]\n")
    assert d["reason"]["code"] == "format"
    assert check("users/u/on/h.toml", None, "")["reason"]["code"] == "data"  # no op makes an empty file
    assert check("hosts/n/host.toml", None, 'users = ["u"]\n')["reason"]["code"] == "frame"
    d = check("users/u/user.toml", FILES["users/u/user.toml"], None)
    assert d == {"file": "users/u/user.toml", "ops": [], "exact": False, "reason": d["reason"]} and d["reason"]["code"] == "deleted"
    # a set file is made with new-set and removed with rm-set (tests/test_set_ops.py has more)
    d = check("sets/s.toml", FILES["sets/s.toml"], None)
    assert d["exact"] and [ops._op_line(o) for o in d["ops"]] == ["rm-set set:s"]
    d = check("sets/n.toml", None, "")
    assert d["exact"] and [ops._op_line(o) for o in d["ops"]] == ["new-set set:n"]


def test_paths_and_targets_are_inverse():
    for target in ["host:h", "user:u", "user:u@h", "set:s", "host:a-b_c"]:
        assert ops.target_of(ops.target_file(target)) == target
    for path in ["hosts/h/hardware.nix", "users/a@b/user.toml", "sets/a/b.toml", "hosts/../host.toml", "x.toml"]:
        assert ops.target_of(path) is None
    assert infer.infer_file("users/a@b/user.toml", None, b"")["reason"]["code"] == "no_target"


# --- Git -----------------------------------------------------------------------------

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


def doc_of(flake, *argv):
    code, doc = as_json("--flake", str(flake), "ops", "infer", *argv)
    assert code == 0, doc
    return doc


def test_the_working_tree_untracked_intent_to_add_and_deleted(flake):
    write(flake, "hosts/h/host.toml", HOST.replace('m = ["k"]', 'm = ["k", "n"]'))
    write(flake, "users/u/on/h.toml", 'use = ["x"]\n')  # untracked
    write(flake, "sets/t.toml", 'use = ["s"]\n')
    git(flake, "add", "--intent-to-add", "sets/t.toml")
    (flake / "sets/s.toml").unlink()
    write(flake, "hosts/h/hardware.nix", "{ }\n")  # not a spec file
    doc = doc_of(flake)
    head = git(flake, "rev-parse", "HEAD").strip()
    assert (doc["schema"], doc["op"], doc["version"], doc["base"]) == (2, "infer", 1, {"rev": "HEAD", "commit": head})
    assert [(f["file"], f["exact"]) for f in doc["files"]] == [
        ("hosts/h/host.toml", True), ("sets/s.toml", True), ("sets/t.toml", True), ("users/u/on/h.toml", True)]
    assert [ops._op_line(o) for o in doc["ops"]] == [
        "add host:h q.m n", "rm-set set:s", "new-set set:t", "attach set:t s", "attach user:u@h x"]


def test_paths_and_base(flake):
    first = git(flake, "rev-parse", "HEAD").strip()
    write(flake, "hosts/h/host.toml", HOST.replace("a = 1", "a = 5"))
    commit(flake, "by hand")
    write(flake, "sets/s.toml", FILES["sets/s.toml"].replace("use = [\"x\"]", "use = [\"x\", \"y\"]"))
    doc = doc_of(flake, "hosts/h/host.toml", "./sets/s.toml", "users/u/user.toml")
    assert [(f["file"], [ops._op_line(o) for o in f["ops"]]) for f in doc["files"]] == [
        ("hosts/h/host.toml", []), ("sets/s.toml", ["attach set:s y"]), ("users/u/user.toml", [])]
    doc = doc_of(flake, "--base", first, "hosts/h/host.toml")
    assert doc["base"] == {"rev": first, "commit": first} and doc["ops"] == [ops.canonical("set", "host:h", ["p.a", "5"])]
    code, err = as_json("--flake", str(flake), "ops", "infer", "hosts/h/hardware.nix")
    assert code == 2 and err["error"]["code"] == "ops_bad_path"
    code, err = as_json("--flake", str(flake), "ops", "infer", "--base", "nope")
    assert code == 2 and err["error"]["code"] == "ops_bad_revision"
    code, err = as_json("--flake", str(flake), "ops", "HEAD", "--staged")
    assert code == 2 and err["error"]["code"] == "ops_invalid_arguments"


def test_staged_reads_the_index(flake):
    write(flake, "hosts/h/host.toml", HOST.replace("a = 1", "a = 2"))
    git(flake, "add", "hosts/h/host.toml")
    write(flake, "hosts/h/host.toml", HOST.replace("a = 1", "a = 3"))  # not staged
    write(flake, "sets/s.toml", FILES["sets/s.toml"] + "# unstaged\n")
    write(flake, "sets/t.toml", 'use = ["x"]\n')
    git(flake, "add", "--intent-to-add", "sets/t.toml")  # nothing staged yet
    git(flake, "rm", "-q", "--cached", "users/u/user.toml")  # a staged deletion
    doc = doc_of(flake, "--staged")
    assert [(f["file"], f["exact"]) for f in doc["files"]] == [("hosts/h/host.toml", True), ("users/u/user.toml", False)]
    assert doc["ops"] == [ops.canonical("set", "host:h", ["p.a", "2"])]
    doc = doc_of(flake, "--staged", "sets/t.toml", "sets/s.toml")
    assert all(f["exact"] and f["ops"] == [] for f in doc["files"])
    assert [ops._op_line(o) for o in doc_of(flake)["ops"]][:1] == ["set host:h p.a 3"]


def test_a_commit_with_the_inferred_trailers_is_not_manual(flake):
    """The round trip nixctl makes: infer, commit with those trailers, `ops REV`."""
    rnd, made = random.Random(7), 0
    for i in range(12):
        current = {p: ((flake / p).read_text() if (flake / p).exists() else None) for p in FILES}
        after = run_ops(current, [random_op(rnd) for _ in range(rnd.randint(1, 5))])
        for p, text in after.items():
            if text is not None:
                write(flake, p, text)
        doc = doc_of(flake)
        exact = [f["file"] for f in doc["files"] if f["exact"]]
        if not exact:
            git(flake, "checkout", "-q", "--", ".")
            continue
        git(flake, "add", "--", *exact)
        git(flake, "commit", "-q", "-m", f"step {i}\n\n" + "\n".join(ops.trailer(o) for o in doc["ops"]))
        git(flake, "checkout", "-q", "--", ".")  # drop what was not exact
        c = only(flake, "HEAD")
        assert c["manual"] is False and c["ops"] == doc["ops"] and c["files"] == exact, (doc, c)
        made += 1
    assert made >= 8


def test_a_flake_in_a_subdirectory(tmp_path):
    top = tmp_path / "top"
    top.mkdir()
    git(top, "init", "-q", "-b", "main")
    flake = top / "nix"
    write(flake, "flake.nix", "{ }\n")
    write(flake, "sets/s.toml", 'use = ["x"]\n')
    write(top, "sets/s.toml", "outside\n")
    commit(top, "init")
    write(flake, "sets/s.toml", 'use = ["x", "y"]\n')
    write(top, "sets/s.toml", "still outside\n")
    write(flake, "sets/new.toml", 'off = ["z"]\n')
    doc = doc_of(flake)
    assert [f["file"] for f in doc["files"]] == ["sets/new.toml", "sets/s.toml"]
    assert [ops._op_line(o) for o in doc["ops"]] == ["new-set set:new", "off set:new z", "attach set:s y"]


def test_text_output(flake):
    write(flake, "sets/s.toml", FILES["sets/s.toml"].replace('["x"]', '["x", "y"]'))
    write(flake, "hosts/h/host.toml", HOST.replace("# a host", "# the host"))
    code, out = ariadne("--flake", str(flake), "ops", "infer")
    assert code == 0 and "sets/s.toml  [exact]\n  attach set:s y\n" in out
    assert "hosts/h/host.toml  [not exact: " in out
    git(flake, "checkout", "-q", "--", ".")
    code, out = ariadne("--flake", str(flake), "ops", "infer")
    assert code == 0 and out == "No spec file changed since HEAD.\n"
