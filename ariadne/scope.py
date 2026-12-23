r"""Scope warning: an edit of a shared file that changes more than one destination
(docs/SPEC.md §1.4, "Scope of an edit").

**Destinations.** What an edit can change is the result of a machine: `host:H` (the
system, and everything the host file gives its users) and `user:U@H` (what U brings
themselves on H). A user's result counts under `host:H` when the host's own tree
reaches the edited set (a cut in the host file reaches its users too), and under
`user:U@H` otherwise. A host file is one destination, so `host:H` and `user:U@H`
targets never warn; `set:S` and `user:U` (its `user.toml`, read on every host that has
U) may.

**When it fires.** `off`, `detach`, `unset` and `remove` (the narrowing ops) on
`set:S` or `user:U`, and `untake` on `host:H` (other machines read the roles a host
holds), when the results of two or more destinations change. `rm-set` never: it is
refused while anything uses the set, so it changes no destination on its own.

**Everything it reports comes from the compiler.** `affects` is computed by evaluating
the graph with the edit applied (in a scratch checkout, never the caller's files) and
comparing it with the graph before (`diff.py`): the destinations with a change entry,
folded as above. An alternative is a narrow edit in one destination's own file: a cut
(`off NODE`) for `off`/`detach`, an override (`set P.S VALUE`, VALUE read from the
evaluated graph; for a `keys` map, `set P.S.KEY VALUE` per key that changes) for
`unset`/`remove`. A small Python model of reachability
(`scope_heuristic.py`) may only *propose* cuts, and drop those it already knows switch
off more (`not_equal`); every alternative offered is **verified** by evaluating the
graph with it and checking with `diff.py` that it changes its destination exactly as
the wide edit does there and changes no other destination. One that does not, or
whose evaluation fails, goes to `unmatched` with reason `unverified`.

**Cost.** For one narrowing edit: one evaluation of the edit (none for a single `spec
--yes` that was written: its own check is that graph), then one evaluation per round
of alternatives. Alternatives on different machines are verified together in one
round (an edit in a host's or a user@host's own file reaches only that machine); a
machine with several alternatives (its host and a user on it) needs as many rounds,
and a machine that holds a role (whose values others read) is verified alone. With
`--here` only the alternatives for `here` are proposed and verified. A round whose
result cannot be told apart (it touches a machine outside the round, or role holders)
is evaluated again one alternative at a time. Nothing is evaluated for edits that are
not narrowing ops on `set:S` or `user:U`.

**Owner (#9, deferred).** Who owns a set is not in the graph yet; when it is,
`owners()` returns them and the warning gains `owners`. Nothing reads it today.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import diff as diff_
from . import scope_heuristic, tomledit
from .core import AriadneError, t

CODE = "graph_wide_effect"
MESSAGE_KEY = "scope.graph_wide_effect"
NARROWING = ("off", "detach", "unset", "remove")
SHARED = ("set", "user")
ROLE_NARROWING = ("untake",)  # on host:H: the machines that read its roles change too
NOWHERE = Path("/nonexistent/ariadne-scope")  # plan_edit's repo when every text is given


def owners(doc, target: str) -> list[str]:
    """Who owns a target (#9). The graph has no owner field yet: always empty."""
    return []


def narrowing(op: str, target: str) -> bool:
    """An edit the warning looks at: a narrowing op on `set:S` or `user:U`, or `untake`
    on `host:H`."""
    kind, _, rest = target.partition(":")
    if op in ROLE_NARROWING:
        return kind == "host"
    return op in NARROWING and kind in SHARED and not (kind == "user" and "@" in rest)


def check_here(raw: str) -> str:
    """`--here TARGET`: `host:H` or `user:U@H`. Raises AriadneError graph_bad_here."""
    from .ops import parse_target
    try:
        kind, _ = parse_target(raw)
    except AriadneError:
        kind = None
    if kind not in ("host", "user@host"):
        raise AriadneError("graph_bad_here", t("graph.bad_here", target=raw))
    return raw


# --- destinations and what changes in them ------------------------------------------

def _raw(entry: dict) -> str:
    return f"host:{entry['host']}" if entry["user"] is None else f"user:{entry['user']}@{entry['host']}"


def _host_of(dest: str) -> str:
    return dest.split("@", 1)[1] if dest.startswith("user:") else dest[len("host:"):]


def _fold(raw: str, set_name: str | None, before: dict) -> str:
    """The destination a changed result belongs to (module docstring)."""
    if raw.startswith("host:") or set_name is None:
        return raw
    tree = before["hosts"].get(_host_of(raw), {}).get("tree", [])
    return f"host:{_host_of(raw)}" if any(n.get("name") == set_name for n in tree) else raw


def _only_errors(e: dict) -> bool:
    return not (e["on"] or e["off"] or e["values"] or e["roles"]["gained"] or e["roles"]["lost"] or e["legacy_debt"])


def _destinations(changes: dict, set_name: str | None, before: dict) -> dict:
    """{destination: the raw results (`host:H`, `user:U@H`) it stands for}. A host whose
    only change is in its errors or warnings, on a machine where users' results change,
    is not a destination of its own: a user's errors are reported on the host (diff.py),
    so they go with those users."""
    out: dict[str, list[str]] = {}
    users = [r for r in sorted(changes) if r.startswith("user:")]
    for r in users:
        out.setdefault(_fold(r, set_name, before), []).append(r)
    for r in sorted(changes):
        if not r.startswith("host:"):
            continue
        mine = sorted({d for d in out if _host_of(d) == _host_of(r)})
        if _only_errors(changes[r]) and mine and f"host:{_host_of(r)}" not in out:
            for d in mine:
                out[d].insert(0, r)
        else:
            out.setdefault(r, []).insert(0, r)
    return out


def _changes(before: dict, after: dict) -> dict:
    """{raw destination: its diff entry} for every result that changes."""
    return {_raw(e): e for e in diff_.diff(before, after)["changes"]}


def _canon(x) -> str:
    return json.dumps(x, sort_keys=True, ensure_ascii=False)


def _effect(e: dict) -> tuple:
    """What a change entry says happened, without where it was written (an alternative
    writes another file than the wide edit, so `via`, `file`, `cut_by` and the winning
    layers differ by design). Errors by code, warnings by count."""
    return (tuple(n["node"] for n in e["on"]), tuple(n["node"] for n in e["off"]),
            tuple((v["slot"], _canon(v["from"]), _canon(v["to"])) for v in e["values"]),
            tuple(sorted(_canon(r) for r in e["roles"]["gained"])),
            tuple(sorted(_canon(r) for r in e["roles"]["lost"])),
            tuple(sorted(x.get("code") or "" for x in e["errors"]["new"])),
            tuple(sorted(x.get("code") or "" for x in e["errors"]["fixed"])),
            len(e["warnings"]["new"]), len(e["warnings"]["fixed"]), _canon(e["legacy_debt"]))


def _top_level_moves(d: dict) -> bool:
    return bool(d["roles"] or d["sets"]["changed"] or d["sets"]["added"] or d["sets"]["removed"]
                or d["catalog"]["added"] or d["catalog"]["removed"]
                or d["destinations"]["added"] or d["destinations"]["removed"])


# --- planning an edit on the scratch state ------------------------------------------

def _plan(before: dict, ops: list[dict], read) -> dict | None:
    """{path: new text} for `ops` planned in order on the scratch state (`read(path)`),
    with every check `spec batch` makes; None when `spec` would refuse one of them."""
    from . import graph, ops as ops_
    texts: dict = {}
    try:
        for o in ops:
            kind, names = graph.parse_target(o["target"])
            path = graph.target_path(before, kind, names)
            if path not in texts:
                texts[path] = read(path)
            ref, value = graph.op_value(o["op"], ops_.named_args(o["op"], o["args"]))
            e = graph.plan_edit(before, o["op"], o["target"], ref, value, repo=NOWHERE, texts=texts)
            texts[path] = e["new"]
    except AriadneError:
        return None
    return texts


# --- proposing alternatives ---------------------------------------------------------

def _slot_meta(doc, ref: str) -> dict:
    p, _, s = ref.partition(".")
    for c in doc["catalog"]:
        if c["name"] == p:
            return c["slots"].get(s, {})
    return {}


def _slot_after(after: dict, raw: str, ref: str) -> dict:
    p, _, s = ref.partition(".")
    h = after["hosts"][_host_of(raw)]
    values = h["values"] if raw.startswith("host:") else h["user_values"][raw[5:].split("@")[0]]["values"]
    return values.get(p, {}).get(s, {})


def _propose(before, after, wide: dict, dest: str, raw: list[str], changes: dict):
    """(ops, None) or (None, reason): the edits in `dest`'s own files to verify."""
    name, args = wide["op"], wide["args"]
    if name in ROLE_NARROWING:
        return [], None  # who holds a role is a fact about several machines: no one file says it alone
    if name in ("off", "detach"):
        node = args[0]
        known = scope_heuristic.catalog_nodes(before)
        if dest.startswith("user:") and node in known and not known[node]["home"]:
            return None, "user_scope"  # spec would refuse it: graph_wrong_scope
        cut = {"op": "off", "target": dest, "args": [node]}
        if scope_heuristic.cut_matches(before, wide, cut, raw) is False:
            return None, "not_equal"
        return [cut], None
    ref = ".".join(args[0].split(".")[:2])  # a `single` map key's alternative sets the whole map there
    meta = _slot_meta(before, ref)
    if meta.get("merge") == "union":
        return None, "union"
    ops = []
    for r in raw:
        if r.startswith("host:") != (meta.get("scope") == "host"):
            continue  # a host-scope slot is the host's result, a user one a user's
        for v in changes[r]["values"]:
            if v["slot"] != ref:
                continue
            if not _slot_after(after, r, ref).get("defined", True):
                return None, "unpredictable"
            try:
                if meta.get("merge") == "keys":
                    sets = _key_sets(r, ref, v["from"], v["to"])
                    if sets is None:
                        return None, "keys"
                    ops += sets
                else:
                    ops.append({"op": "set", "target": r, "args": [ref, tomledit.format_value(v["to"])]})
            except tomledit.TomlEditError:
                return None, "unpredictable"
    return ops, None


def _key_sets(target: str, ref: str, before, after) -> list[dict] | None:
    """The edits of `target`'s file that turn a `keys` map from `before` into `after`: a
    `set P.S.KEY` per key that changes (the whole map when a key is not bare). None when
    a key goes away: a nearer layer overrides a key, it cannot remove one."""
    before = before if isinstance(before, dict) else {}
    after = after if isinstance(after, dict) else {}
    if any(k not in after for k in before):
        return None
    changed = [k for k in sorted(after) if k not in before or _canon(before[k]) != _canon(after[k])]
    if not all(tomledit.BARE_KEY.match(k) for k in changed):
        return [{"op": "set", "target": target, "args": [ref, tomledit.format_value(after)]}]
    return [{"op": "set", "target": target, "args": [f"{ref}.{k}", tomledit.format_value(after[k])]} for k in changed]


def _for_here(items: list, here: str | None) -> list:
    """Only the destinations for `here`: `user:U@H` keeps its own and the host's (when
    the host brings the edit); `host:H` keeps every destination on that machine."""
    if here is None:
        return items
    host = _host_of(here)
    return [d for d in items if d == here
            or (_host_of(d) == host and (here.startswith("host:") or d.startswith("host:")))]


# --- verifying them -----------------------------------------------------------------

def _rounds(props: list, before: dict) -> list[list]:
    """Group the proposals so that no two in a round are on the same machine; one on a
    machine that holds a role is alone in its round."""
    rounds: list[list] = []
    alone = []
    for p in props:
        host = _host_of(p["for"])
        if before["hosts"].get(host, {}).get("roles"):
            alone.append([p])
            continue
        for r in rounds:
            if all(_host_of(q["for"]) != host for q in r):
                r.append(p)
                break
        else:
            rounds.append([p])
    return rounds + alone


def _verify(before: dict, wide_changes: dict, props: list, ev) -> tuple[list, list]:
    """(verified, unverified) proposals, each {"for", "ops", "raw", "texts"}."""
    ok = []
    bad = [p for p in props if p["texts"] is None]
    queue = _rounds([p for p in props if p["texts"] is not None], before)
    while queue:
        round_ = queue.pop(0)
        texts = {k: v for p in round_ for k, v in p["texts"].items()}
        doc = ev.evaluate(texts)
        if doc is None:
            if len(round_) > 1:
                queue = [[p] for p in round_] + queue
            else:
                bad += round_
            continue
        d = diff_.diff(before, doc)
        got = {_raw(e): e for e in d["changes"]}
        hosts = {_host_of(p["for"]) for p in round_}
        stray = _top_level_moves(d) or any(_host_of(r) not in hosts for r in got) \
            or any(e["roles"]["gained"] or e["roles"]["lost"] for e in got.values())
        if stray and len(round_) > 1:
            queue = [[p] for p in round_] + queue  # cannot tell whose it is: one at a time
            continue
        for p in round_:
            mine = {r: e for r, e in got.items() if _host_of(r) == _host_of(p["for"])}
            same = not stray and set(mine) == set(p["raw"]) \
                and all(_effect(mine[r]) == _effect(wide_changes[r]) for r in p["raw"])
            (ok if same else bad).append(p)
    return ok, bad


# --- the warning --------------------------------------------------------------------

def wide_effect(before: dict, op: dict, ev, *, here: str | None = None, after: dict | None = None) -> dict | None:
    """The `graph_wide_effect` warning for one edit `{op, target, args}`, or None.

    `before` is the graph of the scratch state; `ev` evaluates variants of it
    (`ev.read(path)` → the text there or None; `ev.evaluate({path: text})` → the graph
    with those files, or None when that fails); `after`, when given, is the graph with
    the edit already applied (it saves that evaluation)."""
    name, target, args = op["op"], op["target"], list(op.get("args", []))
    if not narrowing(name, target):
        return None
    if after is None:
        texts = _plan(before, [{"op": name, "target": target, "args": args}], ev.read)
        if texts is None:
            return None  # spec refuses it (or it changes nothing): its own error says why
        after = ev.evaluate(texts)
        if after is None:
            return None  # the edit alone does not evaluate: its own check reports that
    changes = _changes(before, after)
    by_dest = _destinations(changes, target[4:] if target.startswith("set:") else None, before)
    affects = sorted(by_dest)
    if len(affects) < 2:
        return None

    wide = {"op": name, "target": target, "args": args}
    props, unmatched = [], []
    for dest in _for_here(affects, here):
        ops, reason = _propose(before, after, wide, dest, by_dest[dest], changes)
        if reason:
            unmatched.append({"target": dest, "reason": reason})
        elif not ops:
            unmatched.append({"target": dest, "reason": "unverified"})
        else:
            props.append({"for": dest, "ops": ops, "raw": by_dest[dest], "texts": _plan(before, ops, ev.read)})
    verified, failed = _verify(before, changes, props, ev)
    unmatched += [{"target": p["for"], "reason": "unverified"} for p in failed]
    unmatched.sort(key=lambda x: x["target"])
    alternative = [o for p in sorted(verified, key=lambda p: p["for"]) for o in p["ops"]]
    return {
        "code": CODE,
        "op": wide,
        "affects": affects,
        "here": here,
        "alternative": alternative,
        "unmatched": unmatched,
        "message_key": MESSAGE_KEY,
        "params": {"op": name, "target": target, "what": args[0] if args else "", "n": len(affects),
                   "affects": ", ".join(affects), "here": here or ""},
    }


def message(warning: dict) -> str:
    """The warning's text in the current language."""
    text = t(MESSAGE_KEY, **warning["params"])
    if warning["alternative"]:
        text += " " + t("scope.alternative", ops="; ".join(
            f"{o['op']} {o['target']} {' '.join(o['args'])}" for o in warning["alternative"]))
    for x in warning["unmatched"]:
        text += " " + t(f"scope.unmatched_{x['reason']}", target=x["target"])
    return text


# --- the scratch checkout `spec` evaluates in ---------------------------------------

class TreeEvaluator:
    """Variants of a scratch checkout (`tree`, a Config): `evaluate(texts)` writes those
    files there, evaluates the graph and puts them back. `count`: evaluations made."""

    def __init__(self, tree, loader=None):
        self.tree = tree
        self.loader = loader
        self.count = 0

    def read(self, path: str) -> str | None:
        from . import graph
        data = graph._read(self.tree.repo / path)
        return None if data is None else graph._text(data)

    def evaluate(self, texts: dict) -> dict | None:
        from . import graph
        edits = [{"path": p, "new": v} for p, v in sorted(texts.items())]
        self.count += 1
        saved, _ = graph._write_files(self.tree.repo, edits)
        try:
            return (self.loader or graph.load)(self.tree)
        except AriadneError:
            return None
        finally:
            graph._restore(self.tree.repo, saved)


def set_state(tree, texts: dict) -> None:
    """Make the scratch checkout's files `texts` (path → text, None: absent), once, before
    anything is evaluated there: the state the edits were planned on."""
    from . import graph
    repo = tree.repo
    for path, text in texts.items():
        full = repo / path
        if text is None:
            if full.exists():
                full.unlink()
                graph._git(repo, "rm", "-q", "--cached", "--ignore-unmatch", "--", path)
        else:
            new = not full.exists()
            graph._write(full, text)
            if new:
                graph._git(repo, "add", "--intent-to-add", "--", path)


def warnings(config, before: dict, entries: list[dict], *, tree=None, state: dict | None = None,
             rev: str | None = None, after: dict | None = None, loader=None) -> list[dict]:
    """The warnings for the `entries` (`{"index", "op", "target", "args", "here"}`) of one
    `spec` or `spec batch`, each with its `message` (and, in a batch, `index`). `before`
    is the graph the edits were planned on. The scratch checkout is `tree` when the
    caller has one (`--base`), else a new one of `rev` (None: the working tree,
    uncommitted edits included); `state` sets files there first (path → text, None:
    absent). `after` is the graph with the edits applied, when the caller has it; it is
    used only when there is one entry. Never raises: what cannot be computed gives no
    warning."""
    from . import graph
    todo = [e for e in entries if narrowing(e["op"], e["target"])]
    if not todo:
        return []

    def run(scratch):
        if state:
            set_state(scratch, state)
        ev = TreeEvaluator(scratch, loader)
        out = []
        for e in todo:
            w = wide_effect(before, e, ev, here=e.get("here"), after=after if len(entries) == 1 else None)
            if w is not None:
                w["message"] = message(w)
                if e.get("index") is not None:
                    w["index"] = e["index"]
                out.append(w)
        return out

    try:
        if tree is not None:
            return run(tree)
        with graph.base_checkout(config.repo, rev) as (scratch, _):
            return run(scratch)
    except AriadneError:
        return []
