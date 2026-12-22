"""`ariadne diff` (SPEC §1.7): the diff of a graph with itself is empty, swapping the
arguments swaps every pair, a known edit shows exactly that edit, the output follows
docs/diff.schema.json and its order does not depend on the order of the inputs."""
from __future__ import annotations

import copy
import json
import random
from pathlib import Path

import pytest

from ariadne import cli, i18n
from ariadne.diff import diff, render
from minischema import errors

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DOC = json.loads((ROOT / "docs" / "diff.schema.json").read_text(encoding="utf-8"))
FIXTURES = {"repo": ROOT / "tests" / "fixtures" / "graph.json",
            **{p.stem: p for p in sorted((ROOT / "tests" / "fixtures" / "graphs").glob("*.json"))}}


def load(name):
    return json.loads(FIXTURES[name].read_text(encoding="utf-8"))


def views(doc):
    """(target, view) for every destination of a graph document."""
    for h, view in doc["hosts"].items():
        yield h, view
        for u, uview in view["user_values"].items():
            yield f"{u}@{h}", uview


def view(doc, target):
    return dict(views(doc))[target]


def changes(d):
    return {c["target"]: c for c in d["changes"]}


def only(d, target):
    """The one destination that changes; checks that nothing else at all does."""
    assert list(changes(d)) == [target], list(changes(d))
    rest = {k: v for k, v in d.items() if k not in ("changes", "empty")}
    assert rest == {"schema": 2, "host": d["host"], "destinations": {"added": [], "removed": []},
                    "catalog": {"added": [], "removed": []}, "sets": {"added": [], "removed": [], "changed": []},
                    "roles": [], "legacy_debt": None, "revs": None}
    assert d["empty"] is False
    return changes(d)[target]


def nonempty(c, *fields):
    """The fields of a destination's change that are not empty."""
    got = set()
    for f in ("on", "off", "values"):
        if c[f]:
            got.add(f)
    for f, pair in (("roles", ("gained", "lost")), ("errors", ("new", "fixed")), ("warnings", ("new", "fixed"))):
        for p in pair:
            if c[f][p]:
                got.add(f"{f}.{p}")
    if c["legacy_debt"]:
        got.add("legacy_debt")
    assert got == set(fields), got


def flip(d):
    """What diff(after, before) must be, given diff(before, after)."""
    ar = lambda x: {**x, "added": x["removed"], "removed": x["added"]}
    ft = lambda x: x and {**x, "from": x["to"], "to": x["from"]}
    nf = lambda x: {"new": x["fixed"], "fixed": x["new"]}
    out = copy.deepcopy(d)
    out["destinations"] = ar(d["destinations"])
    out["catalog"] = ar(d["catalog"])
    out["sets"] = {**ar(d["sets"]), "changed": [{"set": s["set"], "use": ar(s["use"]), "off": ar(s["off"]),
                                                 "roles": ar(s["roles"])} for s in d["sets"]["changed"]]}
    out["roles"] = [ar(r) for r in d["roles"]]
    if d["legacy_debt"]:
        out["legacy_debt"] = {**ft(d["legacy_debt"]), "nodes": [ft(n) for n in d["legacy_debt"]["nodes"]]}
    out["changes"] = [{**c, "on": c["off"], "off": c["on"],
                       "values": [{**v, "from": v["to"], "to": v["from"], "before": v["after"], "after": v["before"]}
                                  for v in c["values"]],
                       "roles": {"gained": c["roles"]["lost"], "lost": c["roles"]["gained"]},
                       "errors": nf(c["errors"]), "warnings": nf(c["warnings"]), "legacy_debt": ft(c["legacy_debt"])}
                      for c in d["changes"]]
    return out


def valid(d):
    assert errors(d, SCHEMA_DOC) == []
    return d


# --- edits on a graph document, the way a change in the spec would show ------------

def cut(doc, target, node, by):
    v = view(doc, target)
    path = next(n for n in v["tree"] if n["name"] == node)
    v["active"].remove(node)
    v["tree"] = [n for n in v["tree"] if n["name"] != node]
    v["cuts"].append({"node": node, "via": path["via"], "file": path["file"], "by": by})
    return path


def set_value(doc, target, prim, slot, value, path):
    s = view(doc, target)["values"][prim][slot]
    for layer in s["layers"]:
        layer["wins"] = False
    s["layers"].append({"level": 2, "value": value, "wins": True, "source": {"kind": "file", "path": path}})
    s["value"] = value


def mutate(doc, rng):
    """One random edit, so that antisymmetry and the schema are checked on many diffs."""
    targets = sorted(t for t, _ in views(doc))
    kind = rng.choice(["cut", "value", "error", "warning", "catalog", "set", "host", "role", "legacy", "user"])
    t = rng.choice(targets)
    v = view(doc, t)
    if kind == "cut" and v["active"]:
        node = rng.choice(v["active"])
        if any(n["name"] == node for n in v["tree"]):
            cut(doc, t, node, v.get("file") or "hosts/x/host.toml")
    elif kind == "value":
        slots = [(p, s) for p, ss in v["values"].items() for s in ss]
        if slots:
            p, s = rng.choice(slots)
            set_value(doc, t, p, s, rng.choice([1, "x", ["a"], False]), "hosts/x/host.toml")
    elif kind == "error" and "errors" in v:
        if v["errors"] and rng.random() < .5:
            v["errors"].pop(rng.randrange(len(v["errors"])))
        else:
            v["errors"].append({"code": "missing", "file": "hosts/x/host.toml", "message": "error[missing]: …"})
    elif kind == "warning" and "warnings" in v:
        v["warnings"].append({"file": "sets/x.toml", "message": "a warning"})
    elif kind == "catalog" and doc["catalog"]:
        doc["catalog"].pop(rng.randrange(len(doc["catalog"])))
    elif kind == "set" and doc["sets"]:
        name = rng.choice(sorted(doc["sets"]))
        doc["sets"][name]["use"].append("extra-node")
    elif kind == "host" and len(doc["hosts"]) > 1:
        doc["hosts"].pop(rng.choice(sorted(doc["hosts"])))
    elif kind == "user":
        h = rng.choice(sorted(doc["hosts"]))
        doc["hosts"][h]["user_values"].pop(next(iter(doc["hosts"][h]["user_values"]), None), None)
    elif kind == "role" and doc["roles"]:
        s = rng.choice(sorted(doc["roles"]))
        r = rng.choice(sorted(doc["roles"][s]))
        doc["roles"][s][r] = sorted(set(doc["roles"][s][r]) ^ {"desktop"})
    elif kind == "legacy":
        for p in doc["catalog"]:
            if p["kind"] == "legacy":
                p["legacy"]["debt"] += 3


# --- properties ---------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_a_graph_against_itself_is_empty(name):
    doc = load(name)
    for host in [None, *doc["hosts"]]:
        d = valid(diff(doc, copy.deepcopy(doc), host))
        assert d["empty"] is True and d["changes"] == [] and d["host"] == host
        assert d == valid(diff(doc, doc, host))


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_swapping_the_arguments_swaps_every_pair(name):
    rng = random.Random(f"diff-{name}")
    base = load(name)
    for _ in range(60):
        a, b = copy.deepcopy(base), copy.deepcopy(base)
        for doc in (a, b):
            for _ in range(rng.randrange(4)):
                mutate(doc, rng)
        for host in (None, rng.choice(sorted(base["hosts"]))):
            ab, ba = valid(diff(a, b, host)), valid(diff(b, a, host))
            assert ba == flip(ab)
            assert ab["empty"] == ba["empty"]


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_the_order_of_the_inputs_does_not_matter_and_they_are_not_changed(name):
    rng = random.Random(name)
    a = load(name)
    b = copy.deepcopy(a)
    for _ in range(5):
        mutate(b, rng)
    before_a, before_b = copy.deepcopy(a), copy.deepcopy(b)
    want = diff(a, b)
    assert (a, b) == (before_a, before_b)

    def shuffle(doc):
        doc = copy.deepcopy(doc)
        rng.shuffle(doc["catalog"])
        doc["hosts"] = dict(rng.sample(sorted(doc["hosts"].items()), len(doc["hosts"])))
        for _, v in views(doc):
            for key in ("active", "tree", "cuts", "errors", "warnings", "roles"):
                if key in v:
                    rng.shuffle(v[key])
        return doc
    assert diff(shuffle(a), shuffle(b)) == want


# --- known edits: exactly those changes, nothing else ------------------------------

def test_cutting_a_node_shows_it_off_with_its_path_and_the_cut():
    a = load("repo")
    b = copy.deepcopy(a)
    path = cut(b, "desktop", "tui", "hosts/desktop/host.toml")
    c = only(valid(diff(a, b)), "desktop")
    nonempty(c, "off")
    assert c["off"] == [{"node": "tui", "kind": "primitive", "via": path["via"], "file": path["file"],
                         "cut_by": ["hosts/desktop/host.toml"]}]
    back = only(diff(b, a), "desktop")
    assert back["on"] == c["off"] and back["off"] == []


def test_a_value_change_names_the_layer_on_each_side():
    a = load("repo")
    b = copy.deepcopy(a)
    set_value(b, "alice@laptop", "tui", "theme", "light", "users/alice/on/laptop.toml")
    c = only(valid(diff(a, b)), "alice@laptop")
    nonempty(c, "values")
    assert c["values"] == [{"slot": "tui.theme", "from": "dark", "to": "light",
                            "before": [{"level": 0, "kind": "default", "file": None}],
                            "after": [{"level": 2, "kind": "file", "file": "users/alice/on/laptop.toml"}]}]


def test_a_value_from_the_nix_spec_carries_its_attribute_and_line():
    a = load("roles")
    nix = [(t, p, s, sl) for t, v in views(a) for p, ss in v["values"].items() for s, sl in ss.items()
           if any(l["wins"] and "attr" in l["source"] for l in sl["layers"])]
    assert nix, "the roles fixture has values written in Nix"
    t, p, s, sl = nix[0]
    b = copy.deepcopy(a)
    set_value(b, t, p, s, "changed", "hosts/x/host.toml")
    v = only(valid(diff(a, b)), t)["values"][0]
    src = next(l["source"] for l in sl["layers"] if l["wins"] and "attr" in l["source"])
    assert any(x.get("attr") == src["attr"] and x.get("line") == src.get("line") for x in v["before"])


def test_moving_a_role_holder():
    a = load("roles")
    assert a["roles"]["party"]["server"] == ["nas"]
    b = copy.deepcopy(a)
    b["roles"]["party"]["server"] = ["media-box"]
    b["hosts"]["nas"]["roles"].remove({"set": "party", "role": "server"})
    b["hosts"]["media-box"]["roles"].append({"set": "party", "role": "server"})
    d = valid(diff(a, b))
    assert d["roles"] == [{"set": "party", "role": "server", "added": ["media-box"], "removed": ["nas"]}]
    got = changes(d)
    assert list(got) == ["media-box", "nas"]
    nonempty(got["media-box"], "roles.gained")
    nonempty(got["nas"], "roles.lost")
    assert got["nas"]["roles"]["lost"] == [{"set": "party", "role": "server"}]
    d["roles"] = []
    d["changes"] = [got["nas"]]
    only(d, "nas")


def test_new_and_fixed_errors_and_warnings():
    a = load("repo")
    b = copy.deepcopy(a)
    fixed = b["hosts"]["laptop"]["errors"].pop()
    new = {"code": "missing", "file": "hosts/desktop/host.toml", "message": "error[missing]: …"}
    b["hosts"]["desktop"]["errors"].append(new)
    b["hosts"]["desktop"]["warnings"].append({"file": "sets/old.toml", "message": "w"})
    d = valid(diff(a, b))
    got = changes(d)
    assert list(got) == ["desktop", "laptop"]
    nonempty(got["desktop"], "errors.new", "warnings.new")
    nonempty(got["laptop"], "errors.fixed")
    assert got["laptop"]["errors"]["fixed"] == [fixed] and got["desktop"]["errors"]["new"] == [new]


def test_the_same_error_twice_counts_twice():
    a = load("repo")
    b = copy.deepcopy(a)
    b["hosts"]["laptop"]["errors"] *= 3
    assert len(only(diff(a, b), "laptop")["errors"]["new"]) == 2
    assert len(only(diff(b, a), "laptop")["errors"]["fixed"]) == 2


def test_top_level_changes():
    a = load("legacy")
    b = copy.deepcopy(a)
    b["catalog"] = [p for p in b["catalog"] if p["name"] != "tui"]
    b["catalog"].append({**copy.deepcopy(a["catalog"][0]), "name": "ghostty", "kind": "program"})
    b["sets"]["studio"]["use"] = ["engine", "ghostty"]
    b["sets"]["new"] = copy.deepcopy(a["sets"]["old"])
    del b["sets"]["old"]
    legacy = next(p for p in b["catalog"] if p["kind"] == "legacy")
    legacy["legacy"]["debt"] += 6
    d = valid(diff(a, b))
    assert d["catalog"] == {"added": [{"name": "ghostty", "kind": "program"}], "removed": [{"name": "tui", "kind": "program"}]}
    assert d["sets"] == {"added": ["new"], "removed": ["old"], "changed": [
        {"set": "studio", "use": {"added": ["ghostty"], "removed": ["base"]},
         "off": {"added": [], "removed": []}, "roles": {"added": [], "removed": []}}]}
    assert d["legacy_debt"] == {"from": 4, "to": 10, "nodes": [{"node": legacy["name"], "from": 4, "to": 10}]}
    assert d["roles"] == [] and d["destinations"] == {"added": [], "removed": []}
    # the legacy node is on somewhere: that destination's debt moves too
    on = [t for t, v in views(a) if legacy["name"] in v["active"]]
    assert sorted(c["target"] for c in d["changes"]) == sorted(on)
    for c in d["changes"]:
        nonempty(c, "legacy_debt")
        assert c["legacy_debt"] == {"from": 4, "to": 10}


def test_destinations_added_and_removed():
    a = load("repo")
    b = copy.deepcopy(a)
    b["hosts"]["server"] = b["hosts"].pop("laptop")
    d = valid(diff(a, b))
    assert d["destinations"] == {"added": ["server", "alice@server"], "removed": ["laptop", "alice@laptop"]}
    assert d["changes"] == []
    assert diff(a, b, "desktop")["empty"] is True
    assert diff(a, b, "server")["destinations"] == {"added": ["server", "alice@server"], "removed": []}


def test_the_schema_rejects_what_it_should():
    d = diff(load("repo"), load("repo"))
    assert errors({**d, "extra": 1}, SCHEMA_DOC)
    assert errors({k: v for k, v in d.items() if k != "changes"}, SCHEMA_DOC)
    assert errors({**d, "schema": 3}, SCHEMA_DOC)


# --- text ---------------------------------------------------------------------------

def _ghostty(doc):
    """`tui` cut wherever it is on, for the summary."""
    b = copy.deepcopy(doc)
    for t, v in views(b):
        if "tui" in v["active"]:
            cut(b, t, "tui", "sets/base.toml")
    return b


def test_the_text_starts_with_a_summary_grouped_by_what_changes():
    a = load("repo")
    out = render(diff(a, _ghostty(a))).splitlines()
    assert out[0] == "This change:"
    assert out[1] == "  removes tui on desktop, alice@desktop and alice@laptop"
    assert "  - tui (primitive): studio → base → tui (now cut by sets/base.toml)" in out
    assert render(diff(a, a)) == "No changes.\n"
    i18n.set_lang("es")
    out = render(diff(a, _ghostty(a))).splitlines()
    assert out[:2] == ["Este cambio:", "  quita tui en desktop, alice@desktop y alice@laptop"]
    assert render(diff(a, a)) == "Sin cambios.\n"


def test_every_kind_of_change_renders(capsys):
    rng = random.Random("render")
    for name in sorted(FIXTURES):
        a = load(name)
        for _ in range(30):
            b = copy.deepcopy(a)
            for _ in range(4):
                mutate(b, rng)
            for lang in ("en", "es"):
                i18n.set_lang(lang)
                text = render(diff(a, b))
                assert text.endswith("\n") and "{" not in text.replace("{\"", "")


# --- command line -------------------------------------------------------------------

def test_cli_json_and_text(tmp_path, capsys):
    a = load("repo")
    pa, pb = tmp_path / "a.json", tmp_path / "b.json"
    pa.write_text(json.dumps(a))
    pb.write_text(json.dumps(_ghostty(a)))
    assert cli.main(["diff", "--graphs", str(pa), str(pb), "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got == valid(diff(a, _ghostty(a)))
    assert cli.main(["diff", "--graphs", str(pa), str(pb), "--host", "laptop"]) == 0
    assert capsys.readouterr().out.splitlines()[1] == "  removes tui on alice@laptop"
    assert cli.main(["--lang", "es", "diff", "--graphs", str(pa), str(pa)]) == 0
    assert capsys.readouterr().out == "Sin cambios.\n"


def test_cli_errors(tmp_path, capsys):
    pa = tmp_path / "a.json"
    pa.write_text(json.dumps(load("repo")))
    bad = tmp_path / "bad.json"
    bad.write_text("{")
    old = tmp_path / "old.json"
    old.write_text(json.dumps({**load("repo"), "schema": 1}))
    for argv, code in ((["--graphs", str(pa), str(tmp_path / "nope.json")], "diff_unreadable"),
                       (["--graphs", str(pa), str(bad)], "graph_invalid"),
                       (["--graphs", str(old), str(pa)], "graph_invalid"),
                       (["--graphs", str(pa), str(pa), "--host", "nowhere"], "graph_unknown_host")):
        assert cli.main(["diff", *argv, "--json"]) == 2
        assert json.loads(capsys.readouterr().out)["error"]["code"] == code


def test_the_example_in_the_spec_is_valid():
    spec = (ROOT / "docs" / "SPEC.md").read_text(encoding="utf-8")
    block = spec[spec.index("### 1.7"):].split("```json", 1)[1].split("```", 1)[0]
    valid(json.loads(block))


# --- revisions: `ariadne diff REV1 [REV2]` -------------------------------------------

import shutil  # noqa: E402
import subprocess  # noqa: E402

from ariadne import diff as diff_mod, graph  # noqa: E402
from ariadne.core import AriadneError, Config  # noqa: E402

needs_git = pytest.mark.skipif(not shutil.which("git"), reason="needs git")


def git(root, *argv):
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *argv],
                          capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def revs(tmp_path, monkeypatch):
    """A throwaway repository with two commits (a flake whose graph a fake builds from
    one file), and a fake `_graph_at` that counts its calls."""
    import tempfile
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(tmp))
    monkeypatch.setattr(tempfile, "tempdir", None)
    root = tmp_path / "flake"
    root.mkdir()
    (root / "flake.nix").write_text("{ outputs = _: { }; }\n")
    (root / "flake.lock").write_text('{"version": 7}\n')
    (root / "which").write_text("repo\n")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "one")
    first = git(root, "rev-parse", "HEAD")
    (root / "which").write_text("roles\n")
    git(root, "commit", "-qam", "two")
    second = git(root, "rev-parse", "HEAD")
    calls = []

    def graph_at(config, commit, rev):
        calls.append(commit)
        name = git(root, "show", f"{commit}:which")
        return load(name)

    real = diff_mod._graph_at
    monkeypatch.setattr(diff_mod, "_graph_at", graph_at)
    monkeypatch.setattr(graph, "load", lambda cfg: load((Path(cfg.repo) / "which").read_text().strip()))
    yield {"root": root, "first": first, "second": second, "calls": calls, "tmp": tmp, "graph_at": real}


def run_diff(root, *argv):
    import io
    from contextlib import redirect_stdout
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(["--lang", "en", "--flake", str(root), "diff", *argv])
    return code, out.getvalue()


@needs_git
def test_two_revisions_are_compared_and_cached(revs):
    root, first, second = revs["root"], revs["first"], revs["second"]
    code, out = run_diff(root, "HEAD~1", "HEAD", "--json")
    d = json.loads(out)
    assert code == 0 and valid(d)
    assert d["revs"] == {"before": {"rev": "HEAD~1", "commit": first}, "after": {"rev": "HEAD", "commit": second}}
    assert {**d, "revs": None} == diff(load("repo"), load("roles"))
    assert revs["calls"] == [first, second]
    lock = diff_mod._lock_key(root, first)
    assert len(lock) == 16 and diff_mod.rev_cache_path(first, lock).is_file()
    code, again = run_diff(root, "HEAD~1", "HEAD", "--json")
    assert json.loads(again) == d and revs["calls"] == [first, second]  # both from the cache
    code, text = run_diff(root, "HEAD~1", "HEAD")
    assert text.splitlines()[0] == f"HEAD~1 ({first[:12]}) → HEAD ({second[:12]})"


@needs_git
def test_one_revision_is_compared_with_the_working_tree(revs):
    root = revs["root"]
    (root / "which").write_text("repo\n")  # uncommitted: back to the first graph
    code, out = run_diff(root, "HEAD", "--json")
    d = json.loads(out)
    assert d["revs"]["after"] == {"rev": None, "commit": None}
    assert {**d, "revs": None} == diff(load("roles"), load("repo"))
    assert revs["calls"] == [revs["second"]]  # the working tree is evaluated, never cached
    assert json.loads(graph.cache_path().read_text()) == load("repo")  # and refreshes graph.json
    assert run_diff(root, "HEAD")[1].splitlines()[0].endswith("→ the working tree")


@needs_git
def test_another_lock_is_another_entry(revs):
    root = revs["root"]
    run_diff(root, "HEAD", "HEAD", "--json")
    (root / "flake.lock").write_text('{"version": 7, "other": true}\n')
    git(root, "commit", "-qam", "lock")
    third = git(root, "rev-parse", "HEAD")
    assert diff_mod._lock_key(root, third) != diff_mod._lock_key(root, revs["second"])
    run_diff(root, "HEAD", "HEAD", "--json")
    assert revs["calls"] == [revs["second"], third]
    (root / "flake.lock").unlink()
    git(root, "commit", "-qam", "no lock")
    assert diff_mod._lock_key(root, git(root, "rev-parse", "HEAD")) == "nolock"


@needs_git
@pytest.mark.parametrize("bad", ["{", '{"schema": 1}'])
def test_a_corrupt_cache_entry_is_rebuilt(revs, bad):
    root, second = revs["root"], revs["second"]
    run_diff(root, "HEAD", "HEAD", "--json")
    path = diff_mod.rev_cache_path(second, diff_mod._lock_key(root, second))
    path.write_text(bad)
    code, out = run_diff(root, "HEAD", "HEAD", "--json")
    assert code == 0 and json.loads(out)["empty"] is True
    assert revs["calls"] == [second, second] and json.loads(path.read_text()) == load("roles")


@needs_git
def test_the_cache_keeps_the_newest(revs, monkeypatch):
    monkeypatch.setattr(diff_mod, "REV_CACHE_KEEP", 2)
    root = revs["root"]
    for i in range(3):
        git(root, "commit", "-q", "--allow-empty", "-m", f"empty {i}")
        run_diff(root, "HEAD", "HEAD", "--json")
    commits = git(root, "log", "--format=%H", "-3").split()
    left = sorted(p.name.split("-")[0] for p in diff_mod.rev_cache_path("x", "y").parent.glob("*.json"))
    assert left == sorted(commits[:2])


@needs_git
@pytest.mark.parametrize("argv, code", [(["nope"], "diff_unknown_rev"), (["HEAD", "nope"], "diff_unknown_rev"),
                                        (["HEAD^{tree}"], "diff_unknown_rev")])
def test_an_unknown_revision(revs, argv, code):
    c, out = run_diff(revs["root"], *argv, "--json")
    assert c == 2 and json.loads(out)["error"]["code"] == code


@pytest.mark.parametrize("argv", [[], ["a", "b", "c"], ["a", "--graphs", "x", "y"]])
def test_revisions_or_graphs_not_both_nor_neither(tmp_path, argv, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--flake", str(tmp_path), "diff", *argv])
    assert e.value.code == 2


def test_revisions_need_git(tmp_path):
    (tmp_path / "flake.nix").write_text("{ }\n")
    c, out = run_diff(tmp_path, "HEAD", "--json")
    assert c == 2 and json.loads(out)["error"]["code"] == "graph_base_needs_git"


@needs_git
@pytest.mark.parametrize("fails", [False, True])
def test_the_temporary_worktree_is_gone_afterwards(revs, monkeypatch, fails):
    root = revs["root"]
    monkeypatch.setattr(diff_mod, "_graph_at", revs["graph_at"])  # the real one, with graph.load faked below
    seen = []

    def load_(cfg):
        seen.append(Path(cfg.repo))
        assert git(root, "worktree", "list", "--porcelain").count("worktree ") == 2
        if fails:
            raise AriadneError("graph_eval_failed", "boom")
        return load("repo")
    monkeypatch.setattr(graph, "load", load_)
    doc = None
    try:
        doc, info = diff_mod.graph_of_rev(Config(repo=root), "HEAD~1")
    except AriadneError as e:
        assert fails and e.code == "graph_eval_failed" and "HEAD~1" in e.message and "boom" in e.message
    assert (doc is None) == fails and seen and seen[0] != root
    assert git(root, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert list(revs["tmp"].iterdir()) == []
