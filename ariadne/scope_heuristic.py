"""A heuristic for the scope warning (docs/SPEC.md §1.4, "Scope of an edit"): a small
Python model of the compiler's reachability, used only to **propose** narrow cuts.

What an edit really changes comes from the compiler (`scope.py` evaluates the graph
with the edit, and with each alternative, and compares them with `diff.py`). This model
decides nothing the user sees on its own: it only says which `off NODE` edits are worth
evaluating, so that a cut it already knows would switch off more than the wide edit
(`not_equal`) costs no evaluation. Every cut it lets through is still checked by a real
evaluation, so where it drifts from the compiler the price is a missed or an unverified
alternative, never a wrong one.

The model follows `walk.nix` (reachability under cuts), `diagnose` (resolve.nix: a user
walks the host's roots plus their own, under both cuts) and `roleSets` (roles.nix: a
host walks the role parts it holds). Only which nodes are on: values are not modelled
(the value an alternative sets is read from the evaluated graph).
"""

from __future__ import annotations


def catalog_nodes(doc) -> dict:
    """name -> {"node": primitive|owned, "home": bool, "owns": [names]}."""
    out = {}
    for p in doc["catalog"]:
        out[p["name"]] = {"node": "primitive", "home": "user" in p["halves"],
                          "owns": [o["name"] for o in p.get("owns", [])]}
        for o in p.get("owns", []):
            out[o["name"]] = {"node": "owned", "home": "user" in o["halves"], "owns": []}
    return out


def world(doc) -> dict:
    """The parts of the document reachability depends on, as plain mutable lists."""
    sets = {s: {"use": list(v["use"]), "off": list(v["off"])} for s, v in doc["sets"].items()}
    parts = {f"{s}/{r}": {"set": s, "use": list(x["use"])}
             for s, v in doc["sets"].items() for r, x in (v.get("roles") or {}).items()}
    hosts = {}
    for h, v in doc["hosts"].items():
        hosts[h] = {
            "use": list(v["use"]), "off": list(v["off"]),
            "take": {(x["set"], x["role"]) for x in v.get("roles", [])},
            "users": {u: {"use": {k: list(x) for k, x in uv["use_by_file"].items()},
                          "off": {k: list(x) for k, x in uv["off_by_file"].items()}}
                      for u, uv in v["user_values"].items()},
        }
    return {"sets": sets, "parts": parts, "hosts": hosts, "nodes": catalog_nodes(doc)}


def _children(w, host: str, name: str) -> tuple[list[str], list[str]]:
    """(what a node leads to, what it cuts below itself), as walk.nix's childrenOf."""
    if name in w["sets"]:
        s = w["sets"][name]
        taken = [f"{name}/{r}" for (set_, r) in sorted(w["hosts"][host]["take"]) if set_ == name
                 and f"{name}/{r}" in w["parts"]]
        return s["use"] + taken, s["off"]
    if name in w["parts"]:
        return w["parts"][name]["use"], []
    node = w["nodes"].get(name)
    return (node["owns"] if node else []), []


def _known(w, name: str) -> bool:
    return name in w["sets"] or name in w["parts"] or name in w["nodes"]


def reach(w, host: str, roots: list[str], cuts: list[str]) -> set[str]:
    """Every node reachable from `roots`: a node is reached if one path to it passes no
    cut; a set's `off` applies below it; cycles stop (walk.nix, names only)."""
    reached: set[str] = set()
    seen: set[tuple[str, frozenset]] = set()

    def visit(name, path, cs):
        if name in cs or name in path:
            return
        key = (name, cs)
        if key in seen:
            return
        seen.add(key)
        reached.add(name)
        names, own_cuts = _children(w, host, name)
        below = cs | frozenset(own_cuts)
        for c in names:
            if _known(w, c):
                visit(c, path | {name}, below)

    for r in roots:
        if _known(w, r):
            visit(r, frozenset(), frozenset(cuts))
    return reached


def _is_set_like(w, name: str) -> bool:
    return name in w["sets"] or name in w["parts"]


def trees(w, host: str) -> dict:
    """{"host": reached, "on": active, "users": {u: (reached, active)}} for one host."""
    h = w["hosts"][host]
    reached = reach(w, host, h["use"], h["off"])
    host_on = {n for n in reached if not _is_set_like(w, n)}
    users = {}
    for u, x in h["users"].items():
        own_use = x["use"].get("user", []) + x["use"].get("user@host", [])
        own_off = x["off"].get("user", []) + x["off"].get("user@host", [])
        r = reach(w, host, h["use"] + own_use, h["off"] + own_off)
        on = {n for n in r if not _is_set_like(w, n)
              and (w["nodes"].get(n, {}).get("home") or n in host_on)}
        users[u] = (r, on)
    return {"host": reached, "on": host_on, "users": users}


def active(w) -> dict:
    """{"host:H" | "user:U@H": frozenset of nodes on} for every destination."""
    out = {}
    for h in w["hosts"]:
        tr = trees(w, h)
        out[f"host:{h}"] = frozenset(tr["on"])
        for u, (_, on) in tr["users"].items():
            out[f"user:{u}@{h}"] = frozenset(on)
    return out


def _target(raw: str):
    kind, _, rest = raw.partition(":")
    if kind == "user" and "@" in rest:
        u, _, h = rest.partition("@")
        return "user@host", {"user": u, "host": h}
    return kind, {kind: rest}


def apply(w, op: dict) -> bool:
    """Apply a structural edit to the model in place: `off`/`detach` on a set or a user,
    `off` on a host or a user@host. False for anything else (not modelled)."""
    name, (kind, names), node = op["op"], _target(op["target"]), (op.get("args") or [None])[0]
    if kind == "set" and name in ("off", "detach") and names["set"] in w["sets"]:
        s = w["sets"][names["set"]]
        if name == "off":
            s["off"].append(node)
        else:
            s["use"] = [n for n in s["use"] if n != node]
        return True
    if kind == "user" and name in ("off", "detach"):
        for h in w["hosts"].values():
            x = h["users"].get(names["user"])
            if x:
                if name == "off":
                    x["off"]["user"] = x["off"].get("user", []) + [node]
                else:
                    x["use"]["user"] = [n for n in x["use"].get("user", []) if n != node]
        return True
    if kind == "host" and name == "off" and names["host"] in w["hosts"]:
        w["hosts"][names["host"]]["off"].append(node)
        return True
    if kind == "user@host" and name == "off" and names["host"] in w["hosts"]:
        x = w["hosts"][names["host"]]["users"].get(names["user"])
        if x is None:
            return False
        x["off"]["user@host"] = x["off"].get("user@host", []) + [node]
        return True
    return False


def simulate(doc, ops: list[dict]) -> dict | None:
    """active() after `ops`, or None when one of them is not modelled."""
    w = world(doc)
    for op in ops:
        if not apply(w, op):
            return None
    return active(w)


def cut_matches(doc, wide: dict, cut: dict, raw: list[str]) -> bool | None:
    """Does `cut` (an `off` in one destination's own file) switch on and off what `wide`
    does in the results `raw` (the destinations it stands for), and leave every other
    result as it is? None when the model cannot tell (an edit it does not model)."""
    before, after, got = simulate(doc, []), simulate(doc, [wide]), simulate(doc, [cut])
    if after is None or got is None:
        return None
    return all(got[d] == (after[d] if d in raw else before[d]) for d in before)
