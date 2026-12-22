r"""Scope warning: an edit of a shared file that reaches more than one destination.

`wide_effect(doc, op, here=None)` is pure: it reads the graph document (schema 2, as
`ariadne graph --json` gives it) and one edit `{op, target, args}` as `spec` and
`spec batch` take it, and returns None or the warning `graph_wide_effect` (SPEC §1.4,
"Scope of an edit"). It writes nothing and evaluates nothing; `spec` calls it before
writing and puts what it returns in its JSON as `warnings` (CONTRACT §3).

**Destinations.** What an edit can change is the result of a machine: `host:H` (the
system, and everything the host file gives its users) and `user:U@H` (what U brings
themselves on H). A user's result counts under `host:H` when the host's own tree
reaches the edited set (a cut in the host file reaches its users too), and under
`user:U@H` otherwise; that is the granularity of `sets[S].used_by`, with a user who
also gets the set from the host folded into the host. A host file is one destination,
so `host:H` and `user:U@H` targets never warn; `user:U` (its `user.toml`, read on
every host that has U) and `set:S` may.

**When it fires.** `off`, `detach`, `unset` and `remove` on `set:S`, and `detach` and
`remove` on `user:U`, when the results of two or more destinations change. "Change" is
computed, not guessed: the destination's `on` nodes before and after (a small replica
of the compiler's reachability, `walk.nix`, below) and the value of each of its slots
(from its layers in the document). A destination that already cuts the node, or whose
own file already decides the slot, does not change and is not listed.

**Alternative.** For each affected destination, the narrow edit that gives it the same
result and leaves every other destination alone, written in its own file: a cut
(`off NODE`) for structural edits, an override (`set P.S VALUE` with the value the slot
would get) for values. A narrow edit is only offered when it reproduces exactly what
the wide edit does to that destination (checked with the same replica); otherwise the
destination is listed in `unmatched` with a reason:
  union        a `union` list cannot lose an item from a nearer file (every layer adds)
  unpredictable  after the edit the slot would have no value or a conflict
  user_scope   a user may not cut a node without a home half (graph_wrong_scope)
  not_equal    the cut would also switch off what arrives by another path
With `here` (the destination the caller is on), `alternative` holds only the edits for
`here` (for `user:U@H`, the host's edit when the host brings it; for `host:H`, every
edit on that machine): "do it only here".

**Limits of the replica.** Values read from a role's holders (layer source `role`) are
taken as the document gives them: an edit that changes the holder's own value is not
followed to the hosts that read it (their result counts as changed only if the read
itself is lost). Values the Nix spec gives a file are layers like any other; `spec`
refuses TOML edits of them before this matters.

**Owner (#9, deferred).** Who owns a set is not in the graph yet; when it is, `owners()`
returns them and the warning gains `owners` (whom to ask). Nothing reads it today.
"""

from __future__ import annotations

import json

from ariadne import tomledit

CODE = "graph_wide_effect"
MESSAGE_KEY = "scope.graph_wide_effect"
WIDE_OPS = {"set": ("off", "detach", "unset", "remove"), "user": ("detach", "remove")}


def owners(doc, target: str) -> list[str]:
    """Who owns a target (#9). The graph has no owner field yet: always empty."""
    return []


# --- the world: what reachability reads ---------------------------------------------

def _catalog_nodes(doc) -> dict:
    """name -> {"node": primitive|owned, "home": bool, "owns": [names]}."""
    out = {}
    for p in doc["catalog"]:
        out[p["name"]] = {"node": "primitive", "home": "user" in p["halves"],
                          "owns": [o["name"] for o in p.get("owns", [])]}
        for o in p.get("owns", []):
            out[o["name"]] = {"node": "owned", "home": "user" in o["halves"], "owns": []}
    return out


def _world(doc) -> dict:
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
    return {"sets": sets, "parts": parts, "hosts": hosts, "nodes": _catalog_nodes(doc)}


def _children(world, host: str, name: str) -> tuple[list[str], list[str]]:
    """(what a node leads to, what it cuts below itself), as walk.nix's childrenOf."""
    if name in world["sets"]:
        s = world["sets"][name]
        taken = [f"{name}/{r}" for (set_, r) in sorted(world["hosts"][host]["take"]) if set_ == name
                 and f"{name}/{r}" in world["parts"]]
        return s["use"] + taken, s["off"]
    if name in world["parts"]:
        return world["parts"][name]["use"], []
    node = world["nodes"].get(name)
    return (node["owns"] if node else []), []


def _known(world, name: str) -> bool:
    return name in world["sets"] or name in world["parts"] or name in world["nodes"]


def _reach(world, host: str, roots: list[str], cuts: list[str]) -> set[str]:
    """Every node reachable from `roots`: a node is reached if one path to it passes no
    cut; a set's `off` applies below it; cycles stop. The replica of walk.nix (only the
    names reached: `via` and `file` do not change what is on)."""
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
        names, own_cuts = _children(world, host, name)
        below = cs | frozenset(own_cuts)
        for c in names:
            if _known(world, c):
                visit(c, path | {name}, below)

    for r in roots:
        if _known(world, r):
            visit(r, frozenset(), frozenset(cuts))
    return reached


def _is_set_like(world, name: str) -> bool:
    return name in world["sets"] or name in world["parts"]


def _trees(world, host: str) -> dict:
    """{"host": reached, "on": active, "users": {u: (reached, active)}} for one host,
    as resolve.nix: a user walks the host's roots plus their own, under both cuts."""
    h = world["hosts"][host]
    reached = _reach(world, host, h["use"], h["off"])
    host_on = {n for n in reached if not _is_set_like(world, n)}
    users = {}
    for u, x in h["users"].items():
        own_use = x["use"].get("user", []) + x["use"].get("user@host", [])
        own_off = x["off"].get("user", []) + x["off"].get("user@host", [])
        r = _reach(world, host, h["use"] + own_use, h["off"] + own_off)
        on = {n for n in r if not _is_set_like(world, n)
              and (world["nodes"].get(n, {}).get("home") or n in host_on)}
        users[u] = (r, on)
    return {"host": reached, "on": host_on, "users": users}


# --- values ---------------------------------------------------------------------------

class _Unknown:
    """A slot whose value the edit leaves undecided (no layer left, or a conflict)."""

    def __eq__(self, other):
        return isinstance(other, _Unknown)

    def __hash__(self):
        return 0

    def __repr__(self):
        return "<unknown>"


UNKNOWN = _Unknown()


def _merge_of(doc, ref: str) -> str:
    p, _, s = ref.partition(".")
    for c in doc["catalog"]:
        if c["name"] == p and s in c["slots"]:
            return c["slots"][s]["merge"]
    return "single"


def _scope_of(doc, ref: str) -> str | None:
    p, _, s = ref.partition(".")
    for c in doc["catalog"]:
        if c["name"] == p and s in c["slots"]:
            return c["slots"][s]["scope"]
    return None


def _layer_node(layer) -> str | None:
    """The set or role part a level-1 layer comes from (the end of its `via`)."""
    src = layer["source"]
    if src["kind"] in ("set", "role") and src.get("via"):
        return src["via"][-1]
    return None


def _contains(world, a: str, b: str) -> bool:
    """Set (or role part) `a` contains `b`, ignoring cuts: who is nearer (resolve.nix,
    roles.nix `next`). A role part contains its own set."""
    def nxt(n):
        if n in world["parts"]:
            x = world["parts"][n]
            us = [u for u in x["use"] if u in world["sets"]]
            return [x["set"]] + us + [p for u in us for p in world["parts"] if p.startswith(u + "/")]
        if n in world["sets"]:
            us = [u for u in world["sets"][n]["use"] if u in world["sets"]]
            return us + [p for u in us for p in world["parts"] if p.startswith(u + "/")]
        return []
    seen, stack = set(), list(nxt(a))
    while stack:
        n = stack.pop()
        if n == b:
            return True
        if n not in seen:
            seen.add(n)
            stack += nxt(n)
    return False


def _key(v):
    return json.dumps(v, sort_keys=True)


def _resolve(world, merge: str, layers) -> object:
    """A slot's value from the layers that remain, by the rules of SPEC §2.3: `union`
    adds every layer's items (returned as the sorted JSON of each, compared as a set);
    `single` takes the highest level, and among sets the nearest (not contained by
    another one that gives it); several values left there, or none, are UNKNOWN."""
    if merge == "union":
        items: dict[str, object] = {}
        for lay in layers:
            for x in (lay["value"] if isinstance(lay["value"], list) else [lay["value"]]):
                items.setdefault(_key(x), x)
        return sorted(items, key=str)  # compared as a set of items
    top = max((lay["level"] for lay in layers), default=None)
    if top is None:
        return UNKNOWN
    at = [lay for lay in layers if lay["level"] == top]
    if top == 1:
        nodes = [_layer_node(lay) for lay in at]
        at = [lay for lay, n in zip(at, nodes)
              if not any(m != n and m is not None and n is not None and _contains(world, m, n) for m in nodes)]
    values = {_key(lay["value"]) for lay in at}
    return json.loads(values.pop()) if len(values) == 1 else UNKNOWN


def _slot_now(merge: str, slot):
    if merge == "union":
        return sorted({_key(x) for x in (slot["value"] or [])}, key=str) if slot.get("defined") else UNKNOWN
    return slot["value"] if slot.get("defined") else UNKNOWN


def _values_after(world, doc, values: dict, keep, edits) -> dict:
    """{P.S: value} for one destination's slots, after dropping the layers `keep`
    refuses and passing the rest through `edits` (`(ref, layers) -> layers`)."""
    out = {}
    for p, slots in values.items():
        for s, slot in slots.items():
            ref = f"{p}.{s}"
            merge = _merge_of(doc, ref)
            layers = [lay for lay in slot["layers"] if keep(lay)]
            for e in edits:
                layers = e(ref, layers)
            same = len(layers) == len(slot["layers"]) and all(a is b for a, b in zip(layers, slot["layers"]))
            out[ref] = _slot_now(merge, slot) if same else _resolve(world, merge, layers)
    return out


# --- results of every destination ----------------------------------------------------

def _results(doc, world, value_edits=()) -> dict:
    """{dest: (frozenset of on nodes, {P.S: value})} for every `host:H` and `user:U@H`
    under `world` and `value_edits` (`(host, user, ref, layers) -> layers`)."""
    out = {}
    for h, hv in doc["hosts"].items():
        tr = _trees(world, h)
        keep = (lambda reached: (lambda lay: _layer_node(lay) is None or _layer_node(lay) in reached))
        out[f"host:{h}"] = (frozenset(tr["on"]),
                            _values_after(world, doc, hv["values"], keep(tr["host"]), _bind(value_edits, h, None)))
        for u, uv in hv["user_values"].items():
            r, on = tr["users"].get(u, (set(), set()))
            out[f"user:{u}@{h}"] = (frozenset(on),
                                    _values_after(world, doc, uv["values"], keep(r), _bind(value_edits, h, u)))
    return out


def _bind(value_edits, host, user):
    return [lambda ref, layers, e=e: e(host, user, ref, layers) for e in value_edits]


# --- the edit -------------------------------------------------------------------------

def _target(raw: str):
    kind, _, rest = raw.partition(":")
    if kind == "user" and "@" in rest:
        u, _, h = rest.partition("@")
        return "user@host", {"user": u, "host": h}
    return kind, {kind: rest}


def _file(doc, kind: str, names: dict) -> str:
    return doc["files"][kind].replace("{host}", names.get("host", "")) \
        .replace("{user}", names.get("user", "")).replace("{set}", names.get("set", ""))


def _apply(doc, world, op: str, kind: str, names: dict, args: list):
    """The world after a structural edit, or the value edit to apply to layers."""
    if op in ("off", "detach") and kind == "set":
        s = world["sets"][names["set"]]
        if op == "off":
            s["off"].append(args[0])
        else:
            s["use"] = [n for n in s["use"] if n != args[0]]
        return None
    if op == "detach" and kind == "user":
        for h in world["hosts"].values():
            x = h["users"].get(names["user"])
            if x:
                x["use"]["user"] = [n for n in x["use"].get("user", []) if n != args[0]]
        return None
    if op == "off" and kind == "host":
        world["hosts"][names["host"]]["off"].append(args[0])
        return None
    if op == "off" and kind == "user@host":
        x = world["hosts"][names["host"]]["users"][names["user"]]
        x["off"]["user@host"] = x["off"].get("user@host", []) + [args[0]]
        return None
    if op in ("unset", "remove"):
        ref = args[0]
        path = _file(doc, kind, names)

        def mine(lay):
            src = lay["source"]
            if kind == "set":  # the set's common part, not a role's
                return src["kind"] == "set" and src.get("set") == names["set"] and "role" not in src
            return src["kind"] == "file" and src.get("path") == path

        def edit(host, user, r, layers):
            if r != ref:
                return layers
            out = []
            for lay in layers:
                if not mine(lay):
                    out.append(lay)
                elif op == "remove":
                    out.append(dict(lay, value=[x for x in lay["value"] if x != args[1]])
                               if isinstance(lay["value"], list) and args[1] in lay["value"] else lay)
            return out
        return edit
    if op == "set" and kind in ("host", "user@host"):
        # Only what the narrow alternative needs: an override in a destination's own
        # file, the nearest layer of that slot there (level 2 host, 3 user@host).
        ref, value = args[0], tomledit.parse_value(args[1])
        path = _file(doc, kind, names)
        level = 2 if kind == "host" else 3

        def put(host, user, r, layers):
            if r != ref or host != names["host"] or user != names.get("user"):
                return layers
            return [x for x in layers if x["source"].get("path") != path] + [
                {"level": level, "value": value, "wins": True, "source": {"kind": "file", "path": path}}]
        return put
    raise ValueError(op)


def _copy(world):
    return {"sets": {s: {"use": list(v["use"]), "off": list(v["off"])} for s, v in world["sets"].items()},
            "parts": world["parts"], "nodes": world["nodes"],
            "hosts": {h: {"use": list(v["use"]), "off": list(v["off"]), "take": v["take"],
                          "users": {u: {"use": {k: list(x) for k, x in uv["use"].items()},
                                        "off": {k: list(x) for k, x in uv["off"].items()}}
                                    for u, uv in v["users"].items()}}
                      for h, v in world["hosts"].items()}}


def _destination(dest: str, set_name, before_trees) -> str:
    """The destination an affected result belongs to (module docstring)."""
    if dest.startswith("host:"):
        return dest
    u, _, h = dest[len("user:"):].partition("@")
    if set_name is not None and set_name in before_trees[h]["host"]:
        return f"host:{h}"
    return dest


def _host_of(dest: str) -> str:
    return dest.split("@", 1)[1] if dest.startswith("user:") else dest[len("host:"):]


def simulate(doc, ops) -> dict:
    """{dest: (on nodes, {P.S: value})} after `ops` (one edit or a list, in order), for
    every destination. The replica the warning is computed with, exported for tests.
    Structural edits: `off`/`detach` on a set, `detach` on a user, `off` on a host or a
    user@host; values: `unset`/`remove` on a set or a file, `set` on a host or user@host."""
    world = _world(doc)
    edits = []
    for op in ([ops] if isinstance(ops, dict) else ops):
        kind, names = _target(op["target"])
        e = _apply(doc, world, op["op"], kind, names, list(op.get("args", [])))
        if e is not None:
            edits.append(e)
    return _results(doc, world, edits)


def results(doc) -> dict:
    """{dest: (on nodes, {P.S: value})} as the document stands."""
    return _results(doc, _world(doc))


def wide_effect(doc, op: dict, here: str | None = None) -> dict | None:
    """The `graph_wide_effect` warning for one edit, or None (module docstring)."""
    name, target, args = op.get("op"), op.get("target", ""), list(op.get("args", []))
    kind, names = _target(target)
    if name not in WIDE_OPS.get(kind, ()):
        return None
    if kind == "set" and names["set"] not in doc["sets"]:
        return None
    if kind == "user" and not any(names["user"] in h["users"] for h in doc["hosts"].values()):
        return None
    if name in ("unset", "remove") and _scope_of(doc, args[0] if args else "") is None:
        return None
    if name in ("off", "detach", "remove") and len(args) < (2 if name == "remove" else 1):
        return None

    world = _world(doc)
    before = results(doc)
    trees = {h: _trees(world, h) for h in doc["hosts"]}
    after = simulate(doc, {"op": name, "target": target, "args": args})
    changed = sorted(d for d in before if before[d] != after[d])
    set_name = names.get("set")
    by_dest: dict[str, list[str]] = {}
    for d in changed:
        by_dest.setdefault(_destination(d, set_name, trees), []).append(d)
    affects = sorted(by_dest)
    if len(affects) < 2:
        return None

    alternative, unmatched = [], []
    for dest in affects:
        ops, reason = _narrow(doc, name, args, dest, by_dest[dest], before, after)
        if reason:
            unmatched.append({"target": dest, "reason": reason})
        else:
            alternative.append({"for": dest, "ops": ops})
    if here is not None:
        hk, hn = _target(here)
        mine = [a for a in alternative if a["for"] == here
                or (_host_of(a["for"]) == hn.get("host") and (hk == "host" or a["for"].startswith("host:")))]
        unmatched = [x for x in unmatched if x["target"] == here
                     or (_host_of(x["target"]) == hn.get("host") and (hk == "host" or x["target"].startswith("host:")))]
        alternative = mine
    ops = [o for a in alternative for o in a["ops"]]
    what = args[0] if args else ""
    return {
        "code": CODE,
        "op": {"op": name, "target": target, "args": args},
        "affects": affects,
        "here": here,
        "alternative": ops,
        "unmatched": unmatched,
        "message_key": MESSAGE_KEY,
        "params": {"op": name, "target": target, "what": what, "n": len(affects),
                   "affects": ", ".join(affects), "here": here or ""},
    }


def _narrow(doc, name, args, dest, results_in, before, after):
    """(ops, None) or (None, reason): the edits in `dest`'s own files that give its
    results what the wide edit gives them and change nothing else."""
    if name in ("off", "detach"):
        node = args[0]
        known = _catalog_nodes(doc)
        if dest.startswith("user:") and node in known and not known[node]["home"]:
            return None, "user_scope"  # spec would refuse it: graph_wrong_scope
        cand = {"op": "off", "target": dest, "args": [node]}
        got = simulate(doc, [cand])
        for d in before:
            want = after[d] if d in results_in else before[d]
            if got[d] != want:
                return None, "not_equal"
        return [cand], None
    # values: an override in the own file of each result that changes
    ref = args[0]
    if _merge_of(doc, ref) == "union":
        return None, "union"
    scope = _scope_of(doc, ref)
    ops = []
    for d in results_in:
        if d.startswith("host:") and scope != "host":
            continue  # only a user's results carry user slots
        if d.startswith("user:") and scope == "host":
            continue
        old, new = before[d][1].get(ref), after[d][1].get(ref)
        if old == new:
            continue
        if new is UNKNOWN:
            return None, "unpredictable"
        ops.append({"op": "set", "target": d, "args": [ref, tomledit.format_value(new)]})
    return ops, None


def message(warning: dict) -> str:
    """The warning's text in the current language."""
    from ariadne.i18n import t
    text = t(MESSAGE_KEY, **warning["params"])
    if warning["alternative"]:
        text += " " + t("scope.alternative", ops="; ".join(
            f"{o['op']} {o['target']} {' '.join(o['args'])}" for o in warning["alternative"]))
    for x in warning["unmatched"]:
        text += " " + t(f"scope.unmatched_{x['reason']}", target=x["target"])
    return text
