"""ariadne.graph (SPEC §1): views, checks, explanations and guarded edits.

tests/fixtures/graph.json is real compiler output for nix/compiler/tests/repo
(regenerate it with tools/make-graph-fixture.sh). The flake is replaced by loaders
that return it (or what the flake would say after an edit), so no Nix is needed.

The fixture: desktop uses `studio` (engine + set `base`, which has the tui) and cuts
`tui/aliases`; laptop uses nothing, and alice's own `studio` brings it the engine,
which laptop lacks (a requirement error). Set `old` is unused.
"""

import copy
import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from conftest import load_fixture
from ariadne import cli, graph
from ariadne.core import Config, AriadneError

DOC = load_fixture("graph.json")
REPO = Path(__file__).resolve().parent.parent / "nix" / "compiler" / "tests" / "repo"


def config(repo):
    return Config(repo=Path(repo))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A copy of the compiler's fixture repo: the files the graph came from."""
    root = tmp_path / "repo"
    for f in REPO.rglob("*.toml"):
        dest = root / f.relative_to(REPO)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(f.read_text())
    monkeypatch.setattr(graph, "load_config", lambda flake=None: config(root))
    monkeypatch.setattr(graph, "load", lambda cfg: copy.deepcopy(DOC))
    return root


def ariadne(*argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(["--lang", "en", *argv])
    return code, out.getvalue()


def as_json(*argv):
    code, out = ariadne(*argv, "--json")
    return code, json.loads(out)


# --- contract ----------------------------------------------------------------------

def test_the_fixture_is_a_valid_graph():
    graph.validate(DOC)


@pytest.mark.parametrize("path", [
    ("schema",), ("catalog",), ("sets",), ("hosts",), ("files",), ("accepts",), ("frame_keys",),
    ("files", "set"), ("accepts", "user@host"), ("hosts", "desktop", "user_values"),
    ("hosts", "desktop", "cuts"), ("hosts", "desktop", "use"),
])
def test_validate_rejects_a_graph_missing_anything_ariadne_uses(path):
    doc = copy.deepcopy(DOC)
    node = doc
    for key in path[:-1]:
        node = node[key]
    del node[path[-1]]
    with pytest.raises(AriadneError) as e:
        graph.validate(doc)
    assert e.value.code == "graph_invalid"


def fake_nix(tmp_path, monkeypatch, *, stdout="", stderr="", code=0):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    script = bindir / "nix"
    script.write_text(f"#!{sys.executable}\nimport sys\nsys.stdout.write({stdout!r})\nsys.stderr.write({stderr!r})\nsys.exit({code})\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")


def test_load_reads_the_flake_output(tmp_path, monkeypatch):
    fake_nix(tmp_path, monkeypatch, stdout=json.dumps(DOC))
    assert graph.load(config(tmp_path)) == DOC


def test_load_says_when_the_flake_has_no_graph(tmp_path, monkeypatch):
    fake_nix(tmp_path, monkeypatch, code=1, stderr="error: flake 'x' does not provide attribute 'packages.x86_64-linux.ariadne.graph' or 'ariadne.graph'\n"
             "error: flake 'x' does not provide attribute 'packages.x86_64-linux.nixctl.graph' or 'nixctl.graph'")
    with pytest.raises(AriadneError) as e:
        graph.load(config(tmp_path))
    assert e.value.code == "graph_unsupported"


def test_load_falls_back_to_the_graph_nixctl_named(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = bindir / "nix"
    script.write_text(f"#!{sys.executable}\nimport sys\n"
                      "if sys.argv[-1] == '.#nixctl.graph':\n"
                      f"    sys.stdout.write({json.dumps(DOC)!r})\n"
                      "else:\n"
                      "    sys.stderr.write(\"error: flake 'x' does not provide attribute '\" + sys.argv[-1][2:] + \"'\")\n"
                      "    sys.exit(1)\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    assert graph.load(config(tmp_path)) == DOC


def test_load_reports_an_evaluation_error(tmp_path, monkeypatch):
    fake_nix(tmp_path, monkeypatch, code=1, stderr="error: the spec of X does not compile")
    with pytest.raises(AriadneError) as e:
        graph.load(config(tmp_path))
    assert e.value.code == "graph_eval_failed" and "does not compile" in e.value.message


def test_load_rejects_bad_json(tmp_path, monkeypatch):
    fake_nix(tmp_path, monkeypatch, stdout="not json")
    with pytest.raises(AriadneError) as e:
        graph.load(config(tmp_path))
    assert e.value.code == "graph_invalid"


# --- views -------------------------------------------------------------------------

def test_overview_lists_machines_their_cuts_and_suggestions(repo):
    code, out = ariadne("graph")
    assert code == 1  # laptop does not compile
    assert "desktop" in out and "laptop" in out and "1 error" in out
    assert "cuts: tui/aliases" in out
    assert "studio: desktop, laptop (alice)" in out  # the host's own set reaches its users: counted once
    assert "nobody uses set `old`" in out


def test_overview_json_is_the_whole_graph(repo):
    code, doc = as_json("graph")
    assert doc == DOC and code == 1


def test_host_view_shows_the_tree_the_cut_and_the_owned_nodes(repo):
    code, out = ariadne("graph", "desktop")
    assert code == 0
    assert "Uses: studio" in out
    assert "cut here: tui/aliases  (studio → base → tui → tui/aliases, in hosts/desktop/host.toml)" in out
    assert "tui/aliases  (fragment, off)" in out
    assert 'alice: extra = ["gimp"]' in out


def test_host_view_for_an_unknown_machine(repo):
    code, _ = ariadne("graph", "nope")
    assert code == 2


def test_primitive_view_json(repo):
    code, doc = as_json("graph", "desktop", "engine")
    assert doc["primitive"]["name"] == "engine" and doc["active"] is True
    assert doc["user_values"]["alice"]["extra"]["value"] == ["gimp"]


def test_sets_view(repo):
    _, doc = as_json("graph", "--sets")
    who = {(u["host"], u["user"], tuple(u["via"])) for u in doc["used_by"]["base"]}
    assert who == {("desktop", None, ("studio", "base")), ("laptop", "alice", ("studio", "base"))}
    assert doc["suggestions"][0]["code"] == "unused_set"
    _, out = ariadne("graph", "--sets")
    assert "includes: engine, base" in out
    assert "desktop cuts: tui/aliases" in out


def test_deviations_are_shown_on_the_edge():
    h = copy.deepcopy(DOC["hosts"]["desktop"])
    h["deviations"] = [{"ref": "engine.x", "value": 2, "set_value": 1, "set": "studio", "file": "hosts/desktop/host.toml"}]
    assert "own value: engine.x = 2 (set studio says 1, in hosts/desktop/host.toml)" in graph._edge_lines(h)


def test_check_exit_code_and_json(repo):
    code, doc = as_json("check")
    assert code == 1 and doc["ok"] is False
    assert doc["hosts"]["laptop"]["errors"][0]["code"] == "requirement"
    assert doc["hosts"]["desktop"]["ok"] is True
    assert doc["suggestions"][0]["set"] == "old"


def test_check_passes_when_everything_compiles(repo, monkeypatch):
    doc = copy.deepcopy(DOC)
    doc["hosts"]["laptop"].update(ok=True, errors=[])
    monkeypatch.setattr(graph, "load", lambda cfg: doc)
    code, out = ariadne("check")
    assert code == 0 and "laptop: ok" in out and "Suggestions:" in out


def test_conformance_summary_in_check(repo, monkeypatch):
    doc = copy.deepcopy(DOC)
    doc["conformance"] = {"files": 7, "in_primitives": 5, "pending": 2, "debt": 2, "by_kind": {"glue": 1, "program": 1}}
    monkeypatch.setattr(graph, "load", lambda cfg: doc)
    _, out = ariadne("check")
    assert "Conformance: 5 of 7 module files are primitives; 2 pending (glue 1, program 1), debt 2" in out
    _, j = as_json("check")
    assert j["conformance"]["debt"] == 2


def test_explain_a_union_shows_every_layer(repo):
    code, doc = as_json("explain", "desktop", "engine.extra")
    assert code == 0 and doc["user"] == "alice" and doc["merge"] == "union" and doc["active"] is True
    assert [layer["source"].get("set") for layer in doc["layers"]] == [None, "studio"]
    _, out = ariadne("explain", "desktop", "engine.extra")
    assert "set studio (attached in hosts/desktop/host.toml)" in out


def test_explain_says_when_the_primitive_is_off_for_that_user(repo):
    _, doc = as_json("explain", "laptop", "engine.access")
    assert doc["active"] is False


@pytest.mark.parametrize("ref,code", [("nope.x", "graph_unknown_primitive"), ("engine.nope", "graph_unknown_slot")])
def test_explain_unknown_names(ref, code):
    with pytest.raises(AriadneError) as e:
        graph._slot(DOC, "desktop", ref, None)
    assert e.value.code == code


def test_explain_asks_for_the_user_when_there_are_several():
    doc = copy.deepcopy(DOC)
    doc["hosts"]["desktop"]["users"] = ["alice", "bob"]
    with pytest.raises(AriadneError) as e:
        graph._slot(doc, "desktop", "engine.access", None)
    assert e.value.code == "graph_need_user"


# --- planning edits ----------------------------------------------------------------

@pytest.mark.parametrize("raw,want", [
    ("host:desktop", ("host", {"host": "desktop"})),
    ("user:alice", ("user", {"user": "alice"})),
    ("user:alice@laptop", ("user@host", {"user": "alice", "host": "laptop"})),
    ("set:studio", ("set", {"set": "studio"})),
])
def test_parse_target(raw, want):
    assert graph.parse_target(raw) == want


@pytest.mark.parametrize("raw", ["desktop", "host:", "box:x", "user:@laptop", "user:alice@"])
def test_bad_targets(raw):
    with pytest.raises(AriadneError) as e:
        graph.parse_target(raw)
    assert e.value.code == "graph_bad_target"


def test_target_paths_follow_the_graph_templates():
    assert graph.target_path(DOC, "user@host", {"user": "alice", "host": "laptop"}) == "users/alice/on/laptop.toml"
    assert graph.target_path(DOC, "set", {"set": "new"}) == "sets/new.toml"


@pytest.mark.parametrize("kind,names,code", [
    ("host", {"host": "nope"}, "graph_unknown_host"),
    ("user", {"user": "bob"}, "graph_unknown_user"),
    ("user@host", {"user": "bob", "host": "desktop"}, "graph_unknown_user"),
])
def test_targets_that_do_not_exist(kind, names, code):
    with pytest.raises(AriadneError) as e:
        graph.target_path(DOC, kind, names)
    assert e.value.code == code


def plan(repo, op, target, ref=None, value=None):
    return graph.plan_edit(DOC, op, target, ref, value, repo=repo)


def test_scope_is_checked_before_writing(repo):
    with pytest.raises(AriadneError) as e:
        plan(repo, "set", "host:desktop", "engine.access", False)
    assert e.value.code == "graph_wrong_scope" and "users/{user}/user.toml" in e.value.message


def test_a_set_accepts_every_scope(repo):
    assert "access = false" in plan(repo, "set", "set:studio", "engine.access", False)["new"]


def test_add_and_remove_work_on_the_file_list_only(repo):
    e = plan(repo, "add", "set:studio", "engine.extra", "inkscape")
    assert 'extra = ["gimp", "inkscape"]' in e["new"]
    with pytest.raises(AriadneError) as err:
        plan(repo, "add", "set:studio", "engine.extra", "gimp")
    assert err.value.code == "graph_noop"
    with pytest.raises(AriadneError) as err:
        plan(repo, "remove", "user:alice", "engine.extra", "gimp")  # comes from `studio`, not this file
    assert err.value.code == "graph_noop" and "explain" in err.value.message


def test_add_needs_a_list(repo):
    with pytest.raises(AriadneError) as e:
        plan(repo, "add", "user:alice", "engine.access", "x")
    assert e.value.code == "graph_not_a_list"


def test_unset_needs_a_value_in_that_file(repo):
    with pytest.raises(AriadneError) as e:
        plan(repo, "unset", "user:alice", "engine.access")
    assert e.value.code == "graph_noop"


def test_attach_and_detach_edit_use(repo):
    e = plan(repo, "attach", "host:laptop", value="studio")
    assert 'users = ["alice"]\nuse = ["studio"]\n' in e["new"]
    assert 'use = ["engine"]' in plan(repo, "attach", "host:laptop", value="engine")["new"]  # a primitive, directly
    gone = plan(repo, "detach", "host:desktop", value="studio")
    assert "use =" not in gone["new"]
    for op, name, code in (("attach", "nope", "graph_unknown_node"), ("attach", "studio", "graph_self_include"),
                           ("attach", "base", "graph_noop"), ("detach", "tui", "graph_noop")):
        with pytest.raises(AriadneError) as err:
            plan(repo, op, "set:studio", value=name)
        assert err.value.code == code, (op, name)


def test_off_and_on_cut_at_any_depth(repo):
    assert 'off = ["tui/aliases"]' in plan(repo, "off", "host:laptop", value="tui/aliases")["new"]
    assert "off =" not in plan(repo, "on", "host:desktop", value="tui/aliases")["new"]
    with pytest.raises(AriadneError) as err:
        plan(repo, "off", "host:desktop", value="tui/aliases")
    assert err.value.code == "graph_noop"
    with pytest.raises(AriadneError) as err:
        plan(repo, "on", "host:laptop", value="tui")
    assert err.value.code == "graph_noop"


def test_a_user_cannot_cut_a_host_level_node(repo):
    with pytest.raises(AriadneError) as e:
        plan(repo, "off", "user:alice", value="engine")
    assert e.value.code == "graph_wrong_scope"
    assert 'off = ["tui"]' in plan(repo, "off", "user:alice", value="tui")["new"]


def test_a_new_file_is_planned_as_created(repo):
    e = plan(repo, "add", "set:new", "engine.extra", "gimp")
    assert e["created"] and e["old"] == "" and e["new"] == '[engine]\nextra = ["gimp"]\n'


# --- applying edits ----------------------------------------------------------------

def with_error(message):
    doc = copy.deepcopy(DOC)
    doc["hosts"]["desktop"]["errors"].append({"code": "scope", "file": "x", "message": message})
    doc["hosts"]["desktop"]["ok"] = False
    return doc


def test_an_edit_that_breaks_the_build_is_undone_byte_for_byte(repo):
    path = repo / "hosts" / "desktop" / "host.toml"
    before = path.read_bytes()
    e = plan(repo, "on", "host:desktop", value="tui/aliases")
    result = graph.apply_edit(config(repo), DOC, e, loader=lambda cfg: with_error("error[x]: broken"))
    assert result["reverted"] and not result["written"]
    assert result["new_errors"] == [{"host": "desktop", "message": "error[x]: broken"}]
    assert path.read_bytes() == before


def test_an_edit_that_stops_evaluating_is_undone(repo):
    path = repo / "hosts" / "desktop" / "host.toml"
    before = path.read_bytes()

    def boom(cfg):
        raise AriadneError("graph_eval_failed", "syntax error")

    result = graph.apply_edit(config(repo), DOC, plan(repo, "on", "host:desktop", value="tui/aliases"), loader=boom)
    assert result["reverted"] and result["failure"]["code"] == "graph_eval_failed"
    assert path.read_bytes() == before


def test_an_undone_new_file_disappears(repo):
    e = plan(repo, "add", "set:new", "engine.extra", "gimp")
    result = graph.apply_edit(config(repo), DOC, e, loader=lambda cfg: with_error("error[x]: broken"))
    assert result["reverted"] and not (repo / "sets" / "new.toml").exists()


def test_old_errors_do_not_block_an_edit_and_fixed_ones_are_counted(repo):
    e = plan(repo, "attach", "host:laptop", value="engine")
    fixed = copy.deepcopy(DOC)
    fixed["hosts"]["laptop"].update(ok=True, errors=[])
    result = graph.apply_edit(config(repo), DOC, e, loader=lambda cfg: fixed)
    assert result["written"] and result["fixed_errors"] == 1
    assert 'use = ["engine"]' in (repo / "hosts" / "laptop" / "host.toml").read_text()


def test_spec_without_yes_writes_nothing(repo):
    path = repo / "hosts" / "desktop" / "host.toml"
    before = path.read_bytes()
    code, doc = as_json("spec", "on", "host:desktop", "tui/aliases")
    assert code == 0 and doc["written"] is False and '-off = ["tui/aliases"]' in doc["diff"]
    assert path.read_bytes() == before


def test_spec_with_yes_writes_and_reports(repo):
    code, doc = as_json("spec", "add", "set:studio", "engine.extra", "inkscape", "--yes")
    assert code == 0 and doc["written"] is True and doc["reverted"] is False
    assert '"inkscape"' in (repo / "sets" / "studio.toml").read_text()


def test_spec_reverted_exits_1(repo, monkeypatch):
    loads = iter([copy.deepcopy(DOC), with_error("error[x]: broken")])
    monkeypatch.setattr(graph, "load", lambda cfg: next(loads))
    code, doc = as_json("spec", "off", "host:laptop", "tui", "--yes")
    assert code == 1 and doc["reverted"] is True


# --- the flake ---------------------------------------------------------------------

def test_the_flake_comes_from_the_argument_then_the_environment_then_the_directory(tmp_path, monkeypatch):
    from ariadne import core
    a, b, c = (tmp_path / n for n in "abc")
    for d in (a, b, c):
        d.mkdir()
        (d / "flake.nix").write_text("{ outputs = _: { }; }\n")
    (c / "sub").mkdir()
    monkeypatch.chdir(c / "sub")
    assert core.load_config().repo == c
    monkeypatch.setenv("ARIADNE_FLAKE", str(b))
    assert core.load_config().repo == b
    assert core.load_config(str(a)).repo == a


def test_no_flake_is_an_error_document(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    code, out = as_json("check")
    assert code == 2 and out["error"]["code"] == "flake_not_found"
    code, out = as_json("--flake", str(tmp_path), "check")
    assert code == 2 and out["error"]["code"] == "flake_not_found"


# --- the Nix spec (SPEC §2.6): `spec` writes TOML only --------------------------------

def nix_doc():
    """The fixture, as if a Nix spec also gave alice's file and desktop's some values."""
    doc = copy.deepcopy(DOC)
    doc["sources"] = ["toml", "nix"]
    doc["nix_spec"] = {
        "users/alice/user.toml": {"attr": "users.alice", "path": "spec.nix", "line": 7, "use": ["engine"], "off": [],
                                  "values": {"engine": {"access": False, "extra": ["vim"]}}},
        "hosts/desktop/host.toml": {"attr": "hosts.desktop", "path": "spec.nix", "line": 2, "use": ["tui"],
                                    "off": ["engine"], "users": ["alice"], "values": {}},
    }
    return doc


@pytest.mark.parametrize("op,target,ref,value", [
    ("set", "user:alice", "engine.access", True),         # a single slot Nix decides
    ("unset", "user:alice", "engine.access", None),       # only Nix has it
    ("add", "user:alice", "engine.extra", "vim"),          # already there, from Nix
    ("remove", "user:alice", "engine.extra", "vim"),       # only Nix has it
    ("attach", "user:alice", None, "engine"),
    ("detach", "host:desktop", None, "tui"),
    ("off", "host:desktop", None, "engine"),
    ("on", "host:desktop", None, "engine"),
])
def test_editing_what_nix_decides_is_refused(repo, op, target, ref, value):
    with pytest.raises(AriadneError) as e:
        graph.plan_edit(nix_doc(), op, target, ref, value, repo=repo)
    assert e.value.code == "graph_from_nix"
    assert "spec.nix:" in e.value.message and ("users.alice" in e.value.message or "hosts.desktop" in e.value.message)


def test_what_joins_nix_can_still_be_written_in_toml(repo):
    doc = nix_doc()
    assert 'extra = ["inkscape"]' in graph.plan_edit(doc, "add", "user:alice", "engine.extra", "inkscape", repo=repo)["new"]
    assert 'extra = ["x"]' in graph.plan_edit(doc, "set", "user:alice", "engine.extra", ["x"], repo=repo)["new"]  # a union slot
    assert "studio" not in graph.plan_edit(doc, "detach", "user:alice", None, "studio", repo=repo)["new"]
    assert 'theme = "light"' in graph.plan_edit(doc, "set", "user:alice", "tui.theme", "light", repo=repo)["new"]


def test_the_cli_refuses_with_the_code(repo, monkeypatch):
    monkeypatch.setattr(graph, "load", lambda cfg: nix_doc())
    code, doc = as_json("spec", "set", "user:alice", "engine.access", "true")
    assert code == 2 and doc["error"]["code"] == "graph_from_nix"


def test_a_nix_layer_says_its_attribute_and_where():
    assert graph.source_text({"kind": "nix", "path": "spec.nix", "line": 4, "attr": "hosts.desktop.engine.x"}) \
        == "hosts.desktop.engine.x in the Nix spec (spec.nix:4)"
    assert graph.source_text({"kind": "nix", "path": None, "line": None, "attr": "hosts.desktop.engine.x"}) \
        == "hosts.desktop.engine.x in the Nix spec (?)"
    text = graph.source_text({"kind": "set", "set": "studio", "via": ["studio"], "attached_in": "hosts/desktop/host.toml",
                              "path": "spec.nix", "line": 9, "attr": "sets.studio.engine.extra"})
    assert text == "set studio (attached in hosts/desktop/host.toml), sets.studio.engine.extra in the Nix spec (spec.nix:9)"


# --- roles (SPEC §2.7) ---------------------------------------------------------------

def test_explain_text_for_a_value_read_from_a_role():
    src = {"kind": "role", "set": "watch", "role": "server", "hosts": ["laptop"], "slot": "beacon.port",
           "via": ["watch"], "attached_in": "hosts/desktop/host.toml", "path": "sets/watch.toml"}
    from ariadne import i18n
    i18n.set_lang("en")
    assert graph.source_text(src) == "role server (laptop), its beacon.port, from set watch (attached in hosts/desktop/host.toml)"
    assert "its name" in graph.source_text(dict(src, slot=None))


def test_a_role_part_is_a_node_the_cli_can_cut():
    doc = copy.deepcopy(DOC)
    doc["sets"]["studio"]["roles"] = {"server": {"many": False, "description": "", "use": [], "values": {}, "from": {}}}
    assert graph.nodes(doc)["studio/server"] == ("role", None)
    assert "studio/server" not in graph.nodes(DOC)


# --- wave 1 together: legacy in the summary, every source kind explained ----------------

def test_conformance_summary_shows_legacy_nodes(repo, monkeypatch):
    doc = copy.deepcopy(DOC)
    doc["conformance"] = {"files": 9, "in_primitives": 5, "in_legacy": 2, "pending": 2, "debt": 2,
                          "by_kind": {"glue": 1, "program": 1}, "legacy": 1, "legacy_debt": 14}
    monkeypatch.setattr(graph, "load", lambda cfg: doc)
    _, out = ariadne("check")
    assert "Legacy: 1 node mounted as it is (2 of the module files), debt 14 lines of code" in out
    doc["conformance"].update(legacy=0, in_legacy=0, legacy_debt=0)
    _, out = ariadne("check")
    assert "Legacy" not in out  # nothing legacy: the line is not there


@pytest.mark.parametrize("src,text", [
    ({"kind": "default"}, "default"),
    ({"kind": "file", "path": "hosts/desktop/host.toml"}, "hosts/desktop/host.toml"),
    ({"kind": "nix", "path": "spec.nix", "line": 4, "attr": "hosts.desktop.engine.x"},
     "hosts.desktop.engine.x in the Nix spec (spec.nix:4)"),
    ({"kind": "set", "set": "studio", "via": ["studio"], "attached_in": "hosts/desktop/host.toml", "path": "sets/studio.toml"},
     "set studio (attached in hosts/desktop/host.toml)"),
    ({"kind": "set", "set": "studio", "via": ["studio"], "attached_in": "hosts/desktop/host.toml",
      "path": "spec.nix", "line": 9, "attr": "sets.studio.engine.extra"},
     "set studio (attached in hosts/desktop/host.toml), sets.studio.engine.extra in the Nix spec (spec.nix:9)"),
    ({"kind": "set", "set": "watch", "role": "server", "via": ["watch"], "attached_in": "hosts/laptop/host.toml",
      "path": "sets/watch.toml"},
     "role server's part of set watch (attached in hosts/laptop/host.toml)"),
    ({"kind": "set", "set": "watch", "role": "server", "via": ["watch"], "attached_in": "hosts/laptop/host.toml",
      "path": "spec.nix", "line": 12, "attr": "sets.watch.roles.server.beacon.port"},
     "role server's part of set watch (attached in hosts/laptop/host.toml), sets.watch.roles.server.beacon.port in the Nix spec (spec.nix:12)"),
    ({"kind": "role", "set": "watch", "role": "server", "hosts": ["nas"], "slot": "beacon.port", "via": ["watch"],
      "attached_in": "hosts/tv/host.toml", "path": "spec.nix", "line": 7, "attr": "sets.watch.from.viewer.port"},
     "role server (nas), its beacon.port, from set watch (attached in hosts/tv/host.toml), "
     "sets.watch.from.viewer.port in the Nix spec (spec.nix:7)"),
])
def test_every_source_kind_has_a_text(src, text):
    from ariadne import i18n
    i18n.set_lang("en")
    assert graph.source_text(src) == text


def test_every_source_kind_has_a_text_in_spanish():
    from ariadne import i18n
    i18n.set_lang("es")
    try:
        part = {"kind": "set", "set": "watch", "role": "server", "via": ["watch"], "attached_in": "h", "path": "x.nix",
                "line": 1, "attr": "sets.watch.roles.server.beacon.port"}
        assert "rol server" in graph.source_text(part) and "especificación en Nix (x.nix:1)" in graph.source_text(part)
    finally:
        i18n.set_lang("en")


# --- commands: the delegation contract (SPEC §1.8) ----------------------------------

def test_commands_lists_every_subcommand_the_parser_has(capsys):
    from ariadne.core import SCHEMA, paths
    code, doc = as_json("commands")
    parser = cli.build_parser()
    sub = next(a for a in parser._actions if a.dest == "command")
    assert code == 0 and doc["commands"] == list(sub.choices)
    assert {"graph", "check", "explain", "spec", "ops", "diff", "commands"} <= set(doc["commands"])
    assert doc["schema"] == SCHEMA and doc["version"]
    assert doc["cache"] == {"graph": str(paths(create=False).cache_dir / "graph.json"),
                            "rev": str(paths(create=False).cache_dir / "rev" / str(SCHEMA))}
    code, text = ariadne("commands")
    assert text.splitlines() == doc["commands"]


def test_the_spec_example_of_commands_has_every_field():
    spec = (Path(__file__).resolve().parent.parent / "docs" / "SPEC.md").read_text(encoding="utf-8")
    block = spec[spec.index("### 1.8"):].split("```json", 1)[1].split("```", 1)[0]
    example = json.loads(block)
    _, doc = as_json("commands")
    assert set(example) == set(doc) and set(example["cache"]) == set(doc["cache"])
    assert example["commands"] == doc["commands"]
