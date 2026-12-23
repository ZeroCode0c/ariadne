"""The graph's JSON Schema (docs/graph.schema.json, SPEC §1.2): the compiler's real
output validates against it, and the schema rejects what it should."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ariadne import graph
from ariadne.core import SCHEMA
from minischema import errors

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DOC = json.loads((ROOT / "docs" / "graph.schema.json").read_text(encoding="utf-8"))
FIXTURES = {"repo": ROOT / "tests" / "fixtures" / "graph.json",
            **{p.stem: p for p in sorted((ROOT / "tests" / "fixtures" / "graphs").glob("*.json"))}}


def load(name):
    return json.loads(FIXTURES[name].read_text(encoding="utf-8"))


def test_the_schema_is_schema_2_like_the_cli():
    assert SCHEMA == 2 and SCHEMA_DOC["properties"]["schema"] == {"const": SCHEMA}
    assert SCHEMA_DOC["$schema"] == "https://json-schema.org/draft/2020-12/schema"


def test_the_fixtures_cover_every_new_kind():
    assert set(FIXTURES) >= {"repo", "legacy", "roles", "keys"}
    kinds = {p["kind"] for p in load("legacy")["catalog"]}
    assert "legacy" in kinds and load("legacy")["conformance"]["legacy"] == 1
    roles = load("roles")
    assert roles["sources"] == ["toml", "nix"] and roles["roles"]
    found = set()

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get("source"), dict):
                found.add((x["source"]["kind"], "attr" in x["source"], "role" in x["source"]))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(roles)
    walk(load("repo"))
    # default, file, nix, set (TOML and Nix), a role part (Nix), a role read (TOML and Nix)
    assert {("default", False, False), ("file", False, False), ("nix", True, False), ("set", False, False),
            ("set", True, True), ("role", False, True), ("role", True, True)} <= found


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_each_fixture_graph_is_valid(name):
    doc = load(name)
    assert errors(doc, SCHEMA_DOC) == []
    graph.validate(doc)  # and the CLI reads it


def _live_graphs():
    """Every graph of nix/compiler/tests/graphs.nix (`live`), or None without nix."""
    if not shutil.which("nix") or not (ROOT / "flake.nix").exists() or os.environ.get("NIX_BUILD_TOP"):
        return None
    expr = ("let lib = (builtins.getFlake (toString ./.)).inputs.nixpkgs.lib; in "
            "(import ./nix/compiler/tests/graphs.nix { inherit lib; }).live")
    try:
        out = subprocess.run(["nix", "eval", "--json", "--impure", "--expr", expr], cwd=ROOT,
                             capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return json.loads(out.stdout) if out.returncode == 0 else None


@pytest.fixture(scope="module")
def live():
    docs = _live_graphs()
    if docs is None:
        pytest.skip("needs nix and the repo checkout (not in the build sandbox)")
    return docs


def test_every_live_graph_is_valid(live):
    assert set(live) >= {"repo", "legacy", "roles", "keys", "nix-only", "twice", "with-errors"}
    for name, doc in live.items():
        assert errors(doc, SCHEMA_DOC) == [], name


def test_the_committed_fixtures_are_what_the_compiler_gives(live):
    for name in FIXTURES:
        assert live[name] == load(name), f"{FIXTURES[name]} is stale: run tools/make-graph-fixture.sh"


def test_the_keys_fixture_has_per_key_provenance():
    """merge = "keys" (SPEC §2.2): its layers say which keys each decides, its
    deviations which key; other slots' layers and deviations have neither field."""
    doc = load("keys")
    assert {s["merge"] for p in doc["catalog"] for s in p["slots"].values()} == {"keys"}
    apps = doc["hosts"]["desktop"]["user_values"]["alice"]["values"]["palette"]["apps"]
    assert [(x["source"]["kind"], x["keys"], x["wins"]) for x in apps["layers"]] == [
        ("default", ["panel"], True), ("set", ["editor"], True), ("nix", ["viewer"], True),
        ("file", [], False), ("file", ["terminal"], True)]
    assert {k for x in apps["layers"] for k in x["keys"]} == set(apps["value"])
    assert doc["hosts"]["desktop"]["deviations"][0]["key"] == "db"
    for name in ("repo", "legacy", "roles"):
        text = json.dumps(load(name))
        assert '"keys":' not in text and '"key":' not in text, name


@pytest.mark.parametrize("what,change", [
    ("a merge that is not one", lambda d: d["catalog"][0]["slots"]["apps"].update(merge="deep")),
    ("keys that are not names", lambda d: _keys_layer(d).update(keys=[1])),
    ("keys that are not a list", lambda d: _keys_layer(d).update(keys="panel")),
    ("a deviation key that is not a name", lambda d: d["hosts"]["desktop"]["deviations"][0].update(key=["db"])),
])
def test_the_schema_rejects_bad_keys_fields(what, change):
    doc = copy.deepcopy(load("keys"))
    change(doc)
    assert errors(doc, SCHEMA_DOC), what


def _keys_layer(doc):
    return doc["hosts"]["desktop"]["user_values"]["alice"]["values"]["palette"]["apps"]["layers"][0]


# --- the schema rejects what it should (and the validator works) ---------------------

def _mutations():
    doc = load("roles")
    host = next(iter(doc["hosts"]))
    layer_path = None
    for prim, slots in doc["hosts"][host]["values"].items():
        for slot, v in slots.items():
            if v["layers"]:
                layer_path = ("hosts", host, "values", prim, slot, "layers", 0)
                break
        if layer_path:
            break
    return [
        ("schema 1", lambda d: d.update(schema=1)),
        ("a missing top key", lambda d: d.pop("roles")),
        ("an unknown top key", lambda d: d.update(extra=1)),
        ("an unknown error code", lambda d: d["hosts"][host]["errors"].append({"code": "nope", "file": "f", "message": "m"})),
        ("an unknown source kind", lambda d: _at(d, layer_path)["source"].update(kind="elsewhere")),
        ("a level out of range", lambda d: _at(d, layer_path).update(level=4)),
        ("a bool where an int goes", lambda d: _at(d, layer_path).update(level=True)),
        ("a host without roles", lambda d: d["hosts"][host].pop("roles")),
        ("a set without spec_files", lambda d: next(iter(d["sets"].values())).pop("spec_files")),
        ("a role part with off", lambda d: d["sets"]["watch"]["roles"]["server"].update(off=[])),
        ("a negative debt", lambda d: d["catalog"][0].update(legacy={"files": [], "debt": -1, "hosts": []})),
        ("conformance without legacy counts", lambda d: d.update(conformance={"files": 1, "in_primitives": 1, "pending": 0,
                                                                              "debt": 0, "by_kind": {}})),
        ("a source not toml or nix", lambda d: d["sources"].append("yaml")),
    ]


def _at(doc, path):
    for key in path:
        doc = doc[key]
    return doc


@pytest.mark.parametrize("what,change", _mutations(), ids=[m[0] for m in _mutations()])
def test_the_schema_rejects(what, change):
    doc = copy.deepcopy(load("roles"))
    change(doc)
    assert errors(doc, SCHEMA_DOC), what


def test_the_error_codes_are_the_compilers():
    """Every compiler.code.* message key (both languages) is an error code the schema allows."""
    allowed = set(SCHEMA_DOC["$defs"]["error"]["properties"]["code"]["enum"])
    for lang in ("en", "es"):
        codes = set()
        for f in (ROOT / "ariadne" / "i18n" / lang).glob("compiler*.json"):
            codes |= {k.split(".", 2)[2] for k in json.loads(f.read_text(encoding="utf-8")) if k.startswith("compiler.code.")}
        assert codes == allowed, lang


def test_the_validator_refuses_keywords_it_does_not_know():
    with pytest.raises(ValueError):
        errors({}, {"type": "object", "patternProperties": {}})
