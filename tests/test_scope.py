"""The scope warning `graph_wide_effect` (ariadne/scope.py, SPEC §1.4 "Scope of an edit").

Three kinds of check:
- the replica of reachability reproduces the compiler: against the fixture graphs, and
  (when nix is there) against the compiler itself on edited copies of its fixture repos;
- worked examples on the fixtures and on small documents built by hand;
- properties over many small random documents: a set one destination uses never warns,
  `affects` never lists a destination that already cuts the node, and the alternative
  for `here` gives `here` what the wide edit gives it and changes nothing else.
"""

import json
import random
import shutil
import subprocess

import pytest
from conftest import FIXTURES, ROOT, load_fixture

from ariadne import i18n, scope

FIXTURE_DOCS = ["graph.json", "graphs/roles.json", "graphs/legacy.json"]


# --- documents built by hand ---------------------------------------------------------

def build(prims, sets, hosts, slots=None):
    """A schema-2 document with only what scope reads, its values in layers as the
    compiler gives them (default < sets < own file < user@host file; a set nearer than the
    sets it contains). prims: {name: {"halves": [...], "owns": {name: halves}}};
    sets: {S: {"use", "off", "values"}}; hosts: {H: {"use", "off", "values",
    "users": {U: {"use", "off", "use_here", "off_here", "values", "values_here"}}}}, a
    user's "use"/"off"/"values" being their user.toml, which must agree across hosts;
    slots: {"P.S": {"scope", "merge", "default"?}}."""
    slots = slots or {}
    catalog = []
    for p, x in prims.items():
        catalog.append({
            "name": p, "kind": "program", "level": "host" if "system" in x["halves"] else "user",
            "halves": x["halves"],
            "owns": [{"name": f"{p}/{o}", "kind": "fragment", "halves": h} for o, h in x.get("owns", {}).items()],
            "slots": {ref.split(".")[1]: dict({"merge": "single"}, **s) for ref, s in slots.items()
                      if ref.split(".")[0] == p},
        })
    doc = {
        "schema": 2,
        "files": {"host": "hosts/{host}/host.toml", "user": "users/{user}/user.toml",
                  "user@host": "users/{user}/on/{host}.toml", "set": "sets/{set}.toml"},
        "catalog": catalog,
        "sets": {s: {"use": v.get("use", []), "off": v.get("off", []), "values": v.get("values", {}),
                     "roles": {}, "used_by": []} for s, v in sets.items()},
        "hosts": {},
    }
    for h, hv in hosts.items():
        doc["hosts"][h] = {
            "use": hv.get("use", []), "off": hv.get("off", []), "roles": [], "users": sorted(hv.get("users", {})),
            "values": {},
            "user_values": {u: {"use_by_file": {"user": x.get("use", []), "user@host": x.get("use_here", [])},
                                "off_by_file": {"user": x.get("off", []), "user@host": x.get("off_here", [])},
                                "values": {}} for u, x in hv.get("users", {}).items()},
        }
    world = scope._world(doc)
    for h, hv in hosts.items():
        tr = scope._trees(world, h)
        doc["hosts"][h]["values"] = _layers(doc, slots, ["host"], tr["host"], [(2, f"hosts/{h}/host.toml", hv.get("values", {}))])
        for u, x in hv.get("users", {}).items():
            reached, _ = tr["users"][u]
            doc["hosts"][h]["user_values"][u]["values"] = _layers(doc, slots, ["user", "user@host"], reached, [
                (2, f"users/{u}/user.toml", x.get("values", {})), (3, f"users/{u}/on/{h}.toml", x.get("values_here", {}))])
    # used_by, as graph.nix: who reaches the set, and users who bring it themselves
    for h, hv in doc["hosts"].items():
        tr = scope._trees(world, h)
        for s in doc["sets"]:
            if s in tr["host"]:
                doc["sets"][s]["used_by"].append({"host": h, "user": None})
            for u, x in hv["user_values"].items():
                own = scope._reach(world, h, x["use_by_file"]["user"] + x["use_by_file"]["user@host"],
                                   hv["off"] + x["off_by_file"]["user"] + x["off_by_file"]["user@host"])
                if s in own:
                    doc["sets"][s]["used_by"].append({"host": h, "user": u})
    return doc


def _layers(doc, slots, scopes, reached, files):
    out = {}
    for ref, s in slots.items():
        if s["scope"] not in scopes:
            continue
        p, k = ref.split(".")
        layers = []
        if "default" in s:
            layers.append({"level": 0, "value": s["default"], "source": {"kind": "default"}})
        for name, v in doc["sets"].items():
            if name in reached and k in v["values"].get(p, {}):
                layers.append({"level": 1, "value": v["values"][p][k],
                               "source": {"kind": "set", "set": name, "path": f"sets/{name}.toml", "via": [name]}})
        for level, path, values in files:
            if k in values.get(p, {}):
                layers.append({"level": level, "value": values[p][k], "source": {"kind": "file", "path": path}})
        value = scope._resolve(scope._world(doc), s.get("merge", "single"), layers)
        if s.get("merge") == "union":
            value = [json.loads(x) for x in value]
        defined = value is not scope.UNKNOWN
        out.setdefault(p, {})[k] = {"value": value if defined else None, "defined": defined, "layers": layers}
    return out


def ops_of(doc):
    """Every edit the warning looks at, on every set and user of `doc`."""
    nodes = sorted(scope._catalog_nodes(doc)) + sorted(doc["sets"])
    users = sorted({u for h in doc["hosts"].values() for u in h["users"]})
    out = []
    for s, v in doc["sets"].items():
        out += [{"op": "off", "target": f"set:{s}", "args": [n]} for n in nodes if n not in v["off"]]
        out += [{"op": "detach", "target": f"set:{s}", "args": [n]} for n in v["use"]]
        for p, slot in v["values"].items():
            for k, val in slot.items():
                out.append({"op": "unset", "target": f"set:{s}", "args": [f"{p}.{k}"]})
                if isinstance(val, list):
                    out += [{"op": "remove", "target": f"set:{s}", "args": [f"{p}.{k}", x]} for x in val]
    for u in users:
        x = next(h["user_values"][u] for h in doc["hosts"].values() if u in h["user_values"])
        out += [{"op": "detach", "target": f"user:{u}", "args": [n]} for n in x["use_by_file"]["user"]]
    return out


def random_doc(rng):
    prims = {}
    for i in range(4):
        halves = rng.choice([["system"], ["user"], ["system", "user"]])
        owns = {"f": rng.choice([["user"], ["system"]])} if rng.random() < 0.5 else {}
        prims[f"p{i}"] = {"halves": halves, "owns": owns}
    nodes = list(prims) + [f"{p}/f" for p, x in prims.items() if x["owns"]]
    slots = {"p0.x": {"scope": "host", "merge": "single", "default": 1},
             "p1.y": {"scope": "user", "merge": "single"},
             "p2.z": {"scope": "user", "merge": "union", "default": []},
             "p3.w": {"scope": "host", "merge": "single", "default": ["a"]}}
    sets = {}
    for i in reversed(range(4)):
        name = f"s{i}"
        inner = [f"s{j}" for j in range(i + 1, 4)]
        use = rng.sample(list(prims) + inner, rng.randint(1, 3))
        values = {}
        if rng.random() < 0.5:
            values.setdefault("p0", {})["x"] = rng.choice([1, 2])
        if rng.random() < 0.4:
            values.setdefault("p1", {})["y"] = rng.choice(["a", "b"])
        if rng.random() < 0.4:
            values.setdefault("p2", {})["z"] = rng.sample(["a", "b", "c"], rng.randint(1, 2))
        if rng.random() < 0.4:
            values.setdefault("p3", {})["w"] = rng.sample(["a", "b", "c"], rng.randint(1, 2))
        sets[name] = {"use": use, "off": rng.sample(nodes, 1) if rng.random() < 0.2 else [], "values": values}
    everything = list(sets) + list(prims)
    user_files = {u: {"use": rng.sample(everything, rng.randint(0, 2)),
                      "off": rng.sample(nodes, 1) if rng.random() < 0.2 else [],
                      "values": {"p1": {"y": "u"}} if rng.random() < 0.2 else {}} for u in ("u0", "u1")}
    hosts = {}
    for h in ("h0", "h1", "h2"):
        users = {}
        for u in rng.sample(["u0", "u1"], rng.randint(0, 2)):
            users[u] = dict(user_files[u], use_here=rng.sample(everything, 1) if rng.random() < 0.3 else [],
                            off_here=rng.sample(nodes + list(sets), 1) if rng.random() < 0.3 else [],
                            values_here={"p2": {"z": ["h"]}} if rng.random() < 0.2 else {})
        hosts[h] = {"use": rng.sample(everything, rng.randint(0, 2)),
                    "off": rng.sample(nodes + list(sets), 1) if rng.random() < 0.3 else [],
                    "values": {"p0": {"x": 5}} if rng.random() < 0.2 else {}, "users": users}
    return build(prims, sets, hosts, slots)


RANDOM = [random_doc(random.Random(seed)) for seed in range(150)]


def warnings_of(doc):
    for op in ops_of(doc):
        yield op, scope.wide_effect(doc, op)


# --- the replica against the compiler ------------------------------------------------

@pytest.mark.parametrize("name", FIXTURE_DOCS)
def test_replica_reproduces_the_fixture_trees(name):
    doc = load_fixture(name)
    world = scope._world(doc)
    for h, hv in doc["hosts"].items():
        tr = scope._trees(world, h)
        assert tr["host"] == {n["name"] for n in hv["tree"]}, h
        assert tr["on"] == set(hv["active"]), h
        for u, uv in hv["user_values"].items():
            reached, on = tr["users"][u]
            assert reached == {n["name"] for n in uv["tree"]}, (h, u)
            assert on == set(uv["active"]), (h, u)


@pytest.mark.parametrize("name", FIXTURE_DOCS)
def test_an_edit_that_changes_nothing_simulates_to_the_document(name):
    doc = load_fixture(name)
    assert scope.simulate(doc, []) == scope.results(doc)


EDITS = {  # repo: tests/fixtures/graph.json's repository
    "repo": [
        ({"op": "off", "target": "set:studio", "args": ["tui"]}, "sets/studio.toml", "off", ["tui"]),
        ({"op": "off", "target": "set:base", "args": ["tui/aliases"]}, "sets/base.toml", "off", ["tui/aliases"]),
        ({"op": "detach", "target": "set:studio", "args": ["engine"]}, "sets/studio.toml", "use", ["base"]),
        ({"op": "detach", "target": "user:alice", "args": ["studio"]}, "users/alice/user.toml", "use", []),
        ({"op": "unset", "target": "set:studio", "args": ["engine.extra"]}, "sets/studio.toml", "engine.extra", None),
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


@pytest.mark.skipif(shutil.which("nix") is None, reason="needs nix")
def test_the_replica_predicts_what_the_compiler_gives(tmp_path):
    """Each edit made for real on a copy of a fixture repo and compiled: every
    destination's `on` nodes and values are what `simulate` said."""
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
        predicted = scope.simulate(load_fixture(fixture), op)
        assert scope.results(new) == predicted, op


# --- worked examples -----------------------------------------------------------------

def test_a_cut_in_a_shared_set_lists_who_it_changes_and_the_narrow_cuts():
    doc = load_fixture("graph.json")
    op = {"op": "off", "target": "set:studio", "args": ["tui"]}
    w = scope.wide_effect(doc, op)
    assert w["code"] == "graph_wide_effect" and w["message_key"] == "scope.graph_wide_effect"
    # alice on desktop gets studio from the host: she counts under host:desktop
    assert w["affects"] == ["host:desktop", "user:alice@laptop"]
    assert w["alternative"] == [{"op": "off", "target": "host:desktop", "args": ["tui"]},
                                {"op": "off", "target": "user:alice@laptop", "args": ["tui"]}]
    here = scope.wide_effect(doc, op, here="user:alice@laptop")
    assert here["affects"] == w["affects"]
    assert here["alternative"] == [{"op": "off", "target": "user:alice@laptop", "args": ["tui"]}]
    # the host is the machine: its user's own edit is "here" too
    assert scope.wide_effect(doc, op, here="host:laptop")["alternative"] == here["alternative"]


def test_a_destination_that_already_cuts_the_node_is_not_affected():
    doc = load_fixture("graph.json")
    # desktop cuts tui/aliases already: only alice on laptop would change
    assert scope.wide_effect(doc, {"op": "off", "target": "set:base", "args": ["tui/aliases"]}) is None


def test_what_only_one_destination_switches_on_does_not_warn():
    doc = load_fixture("graph.json")
    # engine has no home half: only desktop's system has it on
    assert scope.wide_effect(doc, {"op": "detach", "target": "set:studio", "args": ["engine"]}) is None
    # alice gets studio from desktop's host file anyway: only laptop changes
    assert scope.wide_effect(doc, {"op": "detach", "target": "user:alice", "args": ["studio"]}) is None


def test_a_union_value_has_no_narrow_alternative():
    doc = load_fixture("graph.json")
    w = scope.wide_effect(doc, {"op": "unset", "target": "set:studio", "args": ["engine.extra"]})
    assert w["affects"] == ["host:desktop", "user:alice@laptop"]
    assert w["alternative"] == []
    assert w["unmatched"] == [{"target": "host:desktop", "reason": "union"},
                              {"target": "user:alice@laptop", "reason": "union"}]


def test_roles_count_like_any_other_path():
    doc = load_fixture("graphs/roles.json")
    w = scope.wide_effect(doc, {"op": "off", "target": "set:watch", "args": ["beacon"]})
    assert w is None  # only laptop holds watch's server, the one part that brings beacon
    w = scope.wide_effect(doc, {"op": "detach", "target": "set:watch", "args": ["viewer"]})
    assert w["affects"] == ["host:desktop", "host:laptop", "host:media-box"]


def _three_hosts(**host_values):
    return build({"app": {"halves": ["system"]}},
                 {"shared": {"use": ["app"], "values": {"app": {"port": 8080, "tags": ["a", "b"]}}}},
                 {h: {"use": ["shared"], "values": host_values.get(h, {})} for h in ("a", "b", "c")},
                 {"app.port": {"scope": "host", "default": 80}, "app.tags": {"scope": "host", "default": []},
                  "app.name": {"scope": "host"}})


def test_unset_in_a_set_offers_the_value_each_destination_would_get():
    doc = _three_hosts(a={"app": {"port": 9}})  # a decides its port itself
    w = scope.wide_effect(doc, {"op": "unset", "target": "set:shared", "args": ["app.port"]})
    assert w["affects"] == ["host:b", "host:c"]
    assert w["alternative"] == [{"op": "set", "target": "host:b", "args": ["app.port", "80"]},
                                {"op": "set", "target": "host:c", "args": ["app.port", "80"]}]
    w = scope.wide_effect(doc, {"op": "unset", "target": "set:shared", "args": ["app.port"]}, here="host:c")
    assert w["alternative"] == [{"op": "set", "target": "host:c", "args": ["app.port", "80"]}]


def test_remove_from_a_single_list_offers_the_list_without_it():
    doc = _three_hosts()
    w = scope.wide_effect(doc, {"op": "remove", "target": "set:shared", "args": ["app.tags", "a"]}, here="host:a")
    assert w["affects"] == ["host:a", "host:b", "host:c"]
    assert w["alternative"] == [{"op": "set", "target": "host:a", "args": ["app.tags", '["b"]']}]


def test_a_value_left_undecided_has_no_narrow_alternative():
    doc = build({"app": {"halves": ["system"]}},
                {"shared": {"use": ["app"], "values": {"app": {"name": "x"}}}},
                {h: {"use": ["shared"]} for h in ("a", "b")}, {"app.name": {"scope": "host"}})
    w = scope.wide_effect(doc, {"op": "unset", "target": "set:shared", "args": ["app.name"]})
    assert w["alternative"] == [] and {x["reason"] for x in w["unmatched"]} == {"unpredictable"}


def test_a_user_file_read_on_several_hosts_warns():
    prims = {"shell": {"halves": ["user"]}, "kit": {"halves": ["user"]}}
    slots = {"shell.prompt": {"scope": "user", "default": ["$"]}}
    user = {"use": ["shell", "kit"], "values": {"shell": {"prompt": [">", "#"]}}}
    doc = build(prims, {}, {
        "a": {"users": {"ann": dict(user)}},
        "b": {"users": {"ann": dict(user, values_here={"shell": {"prompt": ["%"]}})}},  # decides it here
        "c": {"users": {"ann": dict(user, off_here=["kit"])}},  # cuts it here
    }, slots)
    w = scope.wide_effect(doc, {"op": "remove", "target": "user:ann", "args": ["shell.prompt", "#"]})
    assert w["affects"] == ["user:ann@a", "user:ann@c"]
    assert w["alternative"] == [{"op": "set", "target": "user:ann@a", "args": ["shell.prompt", '[">"]']},
                                {"op": "set", "target": "user:ann@c", "args": ["shell.prompt", '[">"]']}]
    w = scope.wide_effect(doc, {"op": "detach", "target": "user:ann", "args": ["kit"]}, here="user:ann@b")
    assert w["affects"] == ["user:ann@a", "user:ann@b"]
    assert w["alternative"] == [{"op": "off", "target": "user:ann@b", "args": ["kit"]}]
    # host and user@host files are one destination each
    for target in ("host:a", "user:ann@a"):
        assert scope.wide_effect(doc, {"op": "detach", "target": target, "args": ["kit"]}) is None


def test_a_cut_that_would_reach_further_is_not_offered():
    # inner brings tool and its fragment; via `wide` the host cuts the fragment, via
    # `outer` it does not. Detaching inner from outer leaves tool on (through wide) but
    # without its fragment; cutting inner in the host file would switch tool off too.
    prims = {"tool": {"halves": ["user"], "owns": {"f": ["user"]}}}
    sets = {"inner": {"use": ["tool"]}, "outer": {"use": ["inner"]}, "wide": {"use": ["inner"], "off": ["tool/f"]}}
    doc = build(prims, sets, {h: {"use": ["outer", "wide"], "users": {"ann": {}}} for h in ("a", "b")})
    w = scope.wide_effect(doc, {"op": "detach", "target": "set:outer", "args": ["inner"]})
    assert w["affects"] == ["host:a", "host:b"]
    assert w["alternative"] == []
    assert w["unmatched"] == [{"target": "host:a", "reason": "not_equal"}, {"target": "host:b", "reason": "not_equal"}]


def test_a_user_may_not_cut_what_has_no_home_half():
    # the host brings svc without its user fragment (through `hs`); ann's own kit
    # brings it with it. Cutting svc in kit takes the fragment from ann's homes, but
    # ann may not write `off svc` (no home half).
    prims = {"svc": {"halves": ["system"], "owns": {"cfg": ["user"]}}}
    doc = build(prims, {"kit": {"use": ["svc"]}, "hs": {"use": ["svc"], "off": ["svc/cfg"]}},
                {h: {"use": ["hs"], "users": {"ann": {"use": ["kit"]}}} for h in ("a", "b")})
    w = scope.wide_effect(doc, {"op": "off", "target": "set:kit", "args": ["svc"]})
    assert w["affects"] == ["user:ann@a", "user:ann@b"]
    assert w["alternative"] == [] and {x["reason"] for x in w["unmatched"]} == {"user_scope"}


def test_ops_outside_the_rule_never_warn():
    doc = load_fixture("graph.json")
    for op in ({"op": "attach", "target": "set:studio", "args": ["tui"]},
               {"op": "set", "target": "set:studio", "args": ["engine.access", "false"]},
               {"op": "on", "target": "set:studio", "args": ["tui"]},
               {"op": "off", "target": "user:alice", "args": ["tui"]},
               {"op": "off", "target": "set:nowhere", "args": ["tui"]}):
        assert scope.wide_effect(doc, op) is None, op


@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_message_names_what_it_changes(lang):
    i18n.set_lang(lang)
    doc = load_fixture("graph.json")
    w = scope.wide_effect(doc, {"op": "unset", "target": "set:studio", "args": ["engine.extra"]})
    text = scope.message(w)
    assert "host:desktop, user:alice@laptop" in text and "{" not in text
    w = scope.wide_effect(doc, {"op": "off", "target": "set:studio", "args": ["tui"]}, here="host:laptop")
    assert "off user:alice@laptop tui" in scope.message(w)


def test_the_warning_is_plain_json():
    doc = load_fixture("graph.json")
    w = scope.wide_effect(doc, {"op": "off", "target": "set:studio", "args": ["tui"]})
    assert json.loads(json.dumps(w)) == w
    assert scope.owners(doc, "set:studio") == []  # #9: no owner field yet


# --- properties over random documents ------------------------------------------------

def _machines(doc, s):
    """The destinations that use set `s` (used_by, a user the host already brings it to
    folded into the host)."""
    hosts = {x["host"] for x in doc["sets"][s]["used_by"] if x["user"] is None}
    return {f"host:{x['host']}" if x["host"] in hosts else f"user:{x['user']}@{x['host']}"
            for x in doc["sets"][s]["used_by"]}


def test_random_documents_warn_sometimes():
    n = sum(1 for doc in RANDOM for _, w in warnings_of(doc) if w)
    assert n > 50  # the properties below are not vacuous


def test_a_set_one_destination_uses_never_warns():
    for doc in RANDOM:
        for op, w in warnings_of(doc):
            if op["target"].startswith("set:") and len(_machines(doc, op["target"][4:])) <= 1:
                assert w is None, op


def test_affects_lists_only_destinations_whose_result_changes():
    for doc in RANDOM:
        before = scope.results(doc)
        for op, w in warnings_of(doc):
            if not w:
                continue
            after = scope.simulate(doc, op)
            assert len(w["affects"]) >= 2
            for d in w["affects"]:
                host = d.split("@")[1] if d.startswith("user:") else d[5:]
                mine = [r for r in before if r == d or (d.startswith("host:") and r.endswith("@" + host))]
                assert any(before[r] != after[r] for r in mine), (op, d)


def test_affects_never_includes_a_destination_that_already_cuts_the_node():
    for doc in RANDOM:
        for op, w in warnings_of(doc):
            if not w or op["op"] not in ("off", "detach"):
                continue
            node = op["args"][0]
            for d in w["affects"]:
                if d.startswith("host:"):
                    assert node not in doc["hosts"][d[5:]]["off"], (op, d)
                else:
                    u, h = d[5:].split("@")
                    x = doc["hosts"][h]["user_values"][u]["off_by_file"]
                    assert node not in doc["hosts"][h]["off"] + x["user"] + x["user@host"], (op, d)


def test_the_alternative_for_here_changes_only_here():
    checked = 0
    for doc in RANDOM:
        before = scope.results(doc)
        for op, w in warnings_of(doc):
            if not w:
                continue
            wide = scope.simulate(doc, op)
            for d in w["affects"]:
                alt = scope.wide_effect(doc, op, here=d)["alternative"]
                if not alt:
                    continue
                got = scope.simulate(doc, alt)
                host = d.split("@")[1] if d.startswith("user:") else d[5:]
                for r in before:
                    here = r == d or (d.startswith("host:") and (r == d or r.endswith("@" + host)))
                    assert got[r] == (wide[r] if here else before[r]), (op, d, r)
                checked += 1
    assert checked > 50


def test_every_affected_destination_has_an_alternative_or_a_reason():
    for doc in RANDOM:
        for op, w in warnings_of(doc):
            if w:
                covered = {o["target"] for o in w["alternative"]} | {x["target"] for x in w["unmatched"]}
                for d in w["affects"]:
                    host = d.split("@")[1] if d.startswith("user:") else d[5:]
                    assert d in covered or any(t.endswith("@" + host) for t in covered), (op, d)
