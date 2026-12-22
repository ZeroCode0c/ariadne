"""`ariadne diff`: what changes between two graph documents (docs/SPEC.md §1.7).

`diff(before, after, host=None)` is pure: two schema-2 graph documents in, one diff
document out (docs/diff.schema.json), every list in a stable order. Swapping the
arguments swaps every pair (on/off, from/to, before/after, gained/lost, new/fixed,
added/removed) and nothing else. `render` turns it into text, a summary first
("removes ghostty on desktop and laptop") and then the details per destination.

The CLI compares two graph files (`--graphs A B`), or revisions of the flake
(`REV1 [REV2]`, the working tree when REV2 is left out): each revision is evaluated in a
temporary worktree (graph.base_checkout, the machinery of `spec --base`) and kept in a
per-revision cache, `$XDG_CACHE_HOME/ariadne/rev/<schema>/<commit>-<lock>.json`.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

from .core import SCHEMA, AriadneError, emit, git_dirs, load_config, paths, t

__all__ = ["diff", "is_empty", "render", "register", "graph_of_rev", "rev_cache_path"]

REV_CACHE_KEEP = 64  # per-revision graphs kept, newest first


# --- helpers ------------------------------------------------------------------------

def _added_removed(before, after) -> dict:
    b, a = set(before), set(after)
    return {"added": sorted(a - b), "removed": sorted(b - a)}


def _error_key(e: dict):
    return (e.get("code") or "", e.get("file") or "", e.get("message") or "")


def _new_fixed(before: list, after: list) -> dict:
    """Errors (or warnings) that appear and that go away, as multisets."""
    def count(items):
        out: dict = {}
        for e in items:
            out.setdefault(_error_key(e), []).append(e)
        return out
    b, a = count(before), count(after)
    new, fixed = [], []
    for key in sorted(set(a) | set(b)):
        n = len(a.get(key, [])) - len(b.get(key, []))
        if n > 0:
            new += a[key][:n]
        elif n < 0:
            fixed += b[key][:-n]
    return {"new": new, "fixed": fixed}


def _source(layer: dict) -> dict:
    """What a winning layer says about where the value comes from."""
    src = layer.get("source") or {}
    out = {"level": layer.get("level"), "kind": src.get("kind"), "file": src.get("path")}
    for key in ("attr", "line", "set", "role"):
        if src.get(key) is not None:
            out[key] = src[key]
    return out


def _winners(slot: dict) -> list:
    return [_source(layer) for layer in slot.get("layers", []) if layer.get("wins")]


def _legacy_debts(doc) -> dict:
    return {p["name"]: p["legacy"].get("debt", 0) for p in doc.get("catalog", [])
            if p.get("kind") == "legacy" and isinstance(p.get("legacy"), dict)}


def _destinations(doc, host) -> dict:
    """(host, user) -> (view, the host object): the host itself and each user on it."""
    out = {}
    for h, view in doc.get("hosts", {}).items():
        if host is not None and h != host:
            continue
        out[(h, None)] = view
        for u, uview in view.get("user_values", {}).items():
            out[(h, u)] = uview
    return out


def _sort_key(dest):
    h, u = dest
    return (h, u is not None, u or "")


# --- one destination ----------------------------------------------------------------

def _nodes(before: dict, after: dict, kinds_b: dict, kinds_a: dict) -> tuple[list, list]:
    def entry(name, reached, other, kinds):
        node = next((n for n in reached.get("tree", []) if n.get("name") == name), {})
        cut_by = sorted({c.get("by") for c in other.get("cuts", []) if c.get("node") == name and c.get("by")})
        return {"node": name, "kind": node.get("kind") or kinds.get(name) or "primitive",
                "via": list(node.get("via", [name])), "file": node.get("file"), "cut_by": cut_by}
    b, a = set(before.get("active", [])), set(after.get("active", []))
    on = [entry(n, after, before, kinds_a) for n in sorted(a - b)]
    off = [entry(n, before, after, kinds_b) for n in sorted(b - a)]
    return on, off


def _values(before: dict, after: dict) -> list:
    out = []
    vb, va = before.get("values", {}), after.get("values", {})
    for prim in sorted(set(vb) & set(va)):
        for slot in sorted(set(vb[prim]) & set(va[prim])):
            sb, sa = vb[prim][slot], va[prim][slot]
            fb = sb.get("value") if sb.get("defined", True) else None
            fa = sa.get("value") if sa.get("defined", True) else None
            if (bool(sb.get("defined", True)), fb) == (bool(sa.get("defined", True)), fa):
                continue
            out.append({"slot": f"{prim}.{slot}", "from": fb, "to": fa,
                        "before": _winners(sb), "after": _winners(sa)})
    return out


def _roles(before: dict, after: dict) -> dict:
    key = lambda r: (r.get("set", ""), r.get("role", ""))
    b = {key(r) for r in before.get("roles", [])}
    a = {key(r) for r in after.get("roles", [])}
    return {"gained": [{"set": s, "role": r} for s, r in sorted(a - b)],
            "lost": [{"set": s, "role": r} for s, r in sorted(b - a)]}


def _debt_of(view: dict, debts: dict) -> int:
    return sum(debts.get(n, 0) for n in view.get("active", []))


def _destination(h, u, before, after, ctx) -> dict:
    kinds_b, kinds_a, debts_b, debts_a = ctx
    on, off = _nodes(before, after, kinds_b, kinds_a)
    is_host = u is None
    debt = None
    db, da = _debt_of(before, debts_b), _debt_of(after, debts_a)
    if db != da:
        debt = {"from": db, "to": da}
    return {
        "target": h if is_host else f"{u}@{h}", "host": h, "user": u,
        "on": on, "off": off,
        "values": _values(before, after),
        "roles": _roles(before, after) if is_host else {"gained": [], "lost": []},
        # A user's errors are the host's (a host with errors does not build).
        "errors": _new_fixed(before.get("errors", []), after.get("errors", [])) if is_host else {"new": [], "fixed": []},
        "warnings": _new_fixed(before.get("warnings", []), after.get("warnings", [])) if is_host else {"new": [], "fixed": []},
        "legacy_debt": debt,
    }


def _changed(d: dict) -> bool:
    return bool(d["on"] or d["off"] or d["values"] or d["roles"]["gained"] or d["roles"]["lost"]
                or d["errors"]["new"] or d["errors"]["fixed"] or d["warnings"]["new"]
                or d["warnings"]["fixed"] or d["legacy_debt"])


# --- top level ----------------------------------------------------------------------

def _sets(before: dict, after: dict) -> dict:
    sb, sa = before.get("sets", {}), after.get("sets", {})
    changed = []
    for name in sorted(set(sb) & set(sa)):
        use = _added_removed(sb[name].get("use", []), sa[name].get("use", []))
        off = _added_removed(sb[name].get("off", []), sa[name].get("off", []))
        roles = _added_removed(sb[name].get("roles", {}), sa[name].get("roles", {}))
        if any(v for part in (use, off, roles) for v in part.values()):
            changed.append({"set": name, "use": use, "off": off, "roles": roles})
    return {**_added_removed(sb, sa), "changed": changed}


def _catalog(before: dict, after: dict) -> dict:
    kb = {p["name"]: p.get("kind") for p in before.get("catalog", [])}
    ka = {p["name"]: p.get("kind") for p in after.get("catalog", [])}
    return {"added": [{"name": n, "kind": ka[n]} for n in sorted(set(ka) - set(kb))],
            "removed": [{"name": n, "kind": kb[n]} for n in sorted(set(kb) - set(ka))]}


def _holders(before: dict, after: dict) -> list:
    rb, ra = before.get("roles", {}) or {}, after.get("roles", {}) or {}
    out = []
    for s in sorted(set(rb) | set(ra)):
        for r in sorted(set(rb.get(s, {})) | set(ra.get(s, {}))):
            ch = _added_removed(rb.get(s, {}).get(r, []), ra.get(s, {}).get(r, []))
            if ch["added"] or ch["removed"]:
                out.append({"set": s, "role": r, **ch})
    return out


def _legacy(before: dict, after: dict):
    db, da = _legacy_debts(before), _legacy_debts(after)
    nodes = [{"node": n, "from": db.get(n, 0), "to": da.get(n, 0)}
             for n in sorted(set(db) | set(da)) if db.get(n, 0) != da.get(n, 0)]
    if not nodes:
        return None
    return {"from": sum(db.values()), "to": sum(da.values()), "nodes": nodes}


# --- the diff -----------------------------------------------------------------------

def diff(before: dict, after: dict, host: str | None = None) -> dict:
    """What changes from `before` to `after` (two graph documents), per destination
    (each host and each `user@host`; only `host` and its users when given) and at the
    top level. Pure: the arguments are not changed."""
    kinds = lambda doc: {**{s: "set" for s in doc.get("sets", {})},
                         **{p["name"]: p.get("kind") for p in doc.get("catalog", [])}}
    ctx = (kinds(before), kinds(after), _legacy_debts(before), _legacy_debts(after))
    db, da = _destinations(before, host), _destinations(after, host)
    dests = []
    for key in sorted(set(db) & set(da), key=_sort_key):
        d = _destination(*key, db[key], da[key], ctx)
        if _changed(d):
            dests.append(d)
    targets = lambda ds: [h if u is None else f"{u}@{h}" for h, u in sorted(ds, key=_sort_key)]
    added = [k for k in da if k not in db]
    removed = [k for k in db if k not in da]
    doc = {
        "schema": SCHEMA,
        "host": host,
        "empty": True,
        "destinations": {"added": targets(added), "removed": targets(removed)},
        "catalog": _catalog(before, after),
        "sets": _sets(before, after),
        "roles": _holders(before, after),
        "legacy_debt": _legacy(before, after),
        "changes": dests,
        "revs": None,  # what was compared, when it was revisions (the CLI fills it)
    }
    doc["empty"] = is_empty(doc)
    return doc


def is_empty(d: dict) -> bool:
    return not (d["changes"] or d["destinations"]["added"] or d["destinations"]["removed"]
                or d["catalog"]["added"] or d["catalog"]["removed"] or d["sets"]["added"]
                or d["sets"]["removed"] or d["sets"]["changed"] or d["roles"] or d["legacy_debt"])


# --- text ---------------------------------------------------------------------------

def _join(items) -> str:
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return t("diff.list", items=", ".join(items[:-1]), last=items[-1])


def _value(v) -> str:
    return "-" if v is None else json.dumps(v, ensure_ascii=False)


def _src(s: dict) -> str:
    kind = s.get("kind")
    where = s.get("file") or "?"
    if s.get("line") is not None:
        where = f"{where}:{s['line']}"
    if kind == "default":
        return t("diff.src.default")
    if kind == "role":
        return t("diff.src.role", role=s.get("role", "?"), set=s.get("set", "?"), file=where)
    if kind == "set":
        return t("diff.src.set", set=s.get("set", "?"), file=where)
    if s.get("attr"):
        return t("diff.src.nix", attr=s["attr"], file=where)
    return where


def _srcs(items: list) -> str:
    return " + ".join(_src(s) for s in items) or "-"


def _summary(d: dict) -> list[str]:
    """One line per kind of change, grouped by what changes: "removes X on A and B"."""
    groups: dict = {}

    def add(key, target):
        groups.setdefault(key, []).append(target)
    for c in d["changes"]:
        for n in c["on"]:
            add(("on", n["node"]), c["target"])
        for n in c["off"]:
            add(("off", n["node"]), c["target"])
        for v in c["values"]:
            add(("value", v["slot"]), c["target"])
        for r in c["roles"]["gained"]:
            add(("gained", f"{r['set']}/{r['role']}"), c["target"])
        for r in c["roles"]["lost"]:
            add(("lost", f"{r['set']}/{r['role']}"), c["target"])
        if c["errors"]["new"]:
            add(("errors_new", ""), c["target"])
        if c["errors"]["fixed"]:
            add(("errors_fixed", ""), c["target"])
    lines = []
    order = ["off", "on", "value", "lost", "gained", "errors_new", "errors_fixed"]
    for key in sorted(groups, key=lambda k: (order.index(k[0]), k[1])):
        lines.append(t(f"diff.sum.{key[0]}", name=key[1], targets=_join(groups[key])))
    for p in d["catalog"]["added"]:
        lines.append(t("diff.sum.catalog_added", name=p["name"], kind=p["kind"] or "?"))
    for p in d["catalog"]["removed"]:
        lines.append(t("diff.sum.catalog_removed", name=p["name"], kind=p["kind"] or "?"))
    for s in d["sets"]["added"]:
        lines.append(t("diff.sum.set_added", name=s))
    for s in d["sets"]["removed"]:
        lines.append(t("diff.sum.set_removed", name=s))
    for s in d["sets"]["changed"]:
        lines.append(t("diff.sum.set_changed", name=s["set"]))
    for dest in d["destinations"]["added"]:
        lines.append(t("diff.sum.dest_added", name=dest))
    for dest in d["destinations"]["removed"]:
        lines.append(t("diff.sum.dest_removed", name=dest))
    if d["legacy_debt"]:
        lines.append(t("diff.sum.legacy", **{k: d["legacy_debt"][k] for k in ("from", "to")}))
    return lines


def _rev_text(r: dict) -> str:
    if r["commit"] is None:
        return t("diff.worktree")
    return f"{r['rev']} ({r['commit'][:12]})"


def render(d: dict) -> str:
    head = []
    if d.get("revs"):
        head = [t("diff.revs", before=_rev_text(d["revs"]["before"]), after=_rev_text(d["revs"]["after"]))]
    if d["empty"]:
        return "\n".join(head + [t("diff.empty")]) + "\n"
    out = head + [t("diff.summary")]
    out += [f"  {line}" for line in _summary(d)]
    for c in d["changes"]:
        out += ["", c["target"]]
        for n in c["on"]:
            cut = t("diff.was_cut", by=_join(n["cut_by"])) if n["cut_by"] else ""
            out.append(f"  + {n['node']} ({n['kind']}): {' → '.join(n['via'])}{cut}")
        for n in c["off"]:
            cut = t("diff.cut_by", by=_join(n["cut_by"])) if n["cut_by"] else ""
            out.append(f"  - {n['node']} ({n['kind']}): {' → '.join(n['via'])}{cut}")
        for v in c["values"]:
            out.append(f"  ~ {v['slot']}: {_value(v['from'])} → {_value(v['to'])}")
            out.append("      " + t("diff.by", before=_srcs(v["before"]), after=_srcs(v["after"])))
        for r in c["roles"]["gained"]:
            out.append("  + " + t("diff.role", role=r["role"], set=r["set"]))
        for r in c["roles"]["lost"]:
            out.append("  - " + t("diff.role", role=r["role"], set=r["set"]))
        for e in c["errors"]["new"]:
            out.append("  ! " + t("diff.error_new", code=e.get("code", "?"), file=e.get("file", "?")))
        for e in c["errors"]["fixed"]:
            out.append("  ✓ " + t("diff.error_fixed", code=e.get("code", "?"), file=e.get("file", "?")))
        for w in c["warnings"]["new"]:
            out.append("  ? " + t("diff.warning_new", file=w.get("file", "?")))
        for w in c["warnings"]["fixed"]:
            out.append("  ✓ " + t("diff.warning_fixed", file=w.get("file", "?")))
        if c["legacy_debt"]:
            out.append("  " + t("diff.legacy_here", **{k: c["legacy_debt"][k] for k in ("from", "to")}))
    if d["sets"]["changed"]:
        out += ["", t("diff.sets")]
        for s in d["sets"]["changed"]:
            parts = []
            for field in ("use", "off", "roles"):
                parts += [f"{field} +{x}" for x in s[field]["added"]] + [f"{field} -{x}" for x in s[field]["removed"]]
            out.append(f"  {s['set']}: {', '.join(parts)}")
    if d["roles"]:
        out += ["", t("diff.holders")]
        for r in d["roles"]:
            parts = [f"+{h}" for h in r["added"]] + [f"-{h}" for h in r["removed"]]
            out.append(f"  {r['set']}/{r['role']}: {' '.join(parts)}")
    if d["legacy_debt"]:
        out += ["", t("diff.legacy")]
        for n in d["legacy_debt"]["nodes"]:
            out.append(f"  {n['node']}: {n['from']} → {n['to']}")
    return "\n".join(out) + "\n"


# --- command line -------------------------------------------------------------------

def _read(path: str) -> dict:
    from .graph import validate  # the same shape checks as an evaluated graph
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as e:
        raise AriadneError("diff_unreadable", t("diff.unreadable", path=path, error=e.strerror or str(e)))
    except ValueError:
        raise AriadneError("graph_invalid", t("graph.invalid", what=f"JSON: {path}"))
    validate(doc)
    return doc


# --- revisions ----------------------------------------------------------------------

def _git(repo: Path, *argv) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-C", str(repo), *argv],
                              capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess(argv, 127, b"", str(e).encode())


def _commit(repo: Path, rev: str) -> str:
    """The full hash of `rev` (any commit-ish). Raises diff_unknown_rev."""
    if not git_dirs(repo):
        raise AriadneError("graph_base_needs_git", t("graph.base_needs_git", path=str(repo)))
    r = _git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}")
    commit = r.stdout.decode(errors="replace").strip()
    if r.returncode != 0 or not commit:
        raise AriadneError("diff_unknown_rev", t("diff.unknown_rev", rev=rev))
    return commit


def _lock_key(repo: Path, commit: str) -> str:
    """The first 16 hex digits of the SHA-256 of the lock the evaluation reads: the
    reference lock when one is given (SPEC §1), else the flake's flake.lock at `commit`
    (`nolock` without one)."""
    from .graph import reference_lock
    ref = reference_lock()
    if ref:
        return "ref" + hashlib.sha256(ref.read_bytes()).hexdigest()[:13]
    prefix = _git(repo, "rev-parse", "--show-prefix").stdout.decode(errors="replace").strip()
    r = _git(repo, "cat-file", "blob", f"{commit}:{prefix}flake.lock")
    return hashlib.sha256(r.stdout).hexdigest()[:16] if r.returncode == 0 else "nolock"


def rev_cache_path(commit: str, lock: str) -> Path:
    return paths().cache_dir / "rev" / str(SCHEMA) / f"{commit}-{lock}.json"


def _graph_at(config, commit: str, rev: str) -> dict:
    """The graph of `commit`, evaluated in a temporary worktree (graph.base_checkout:
    removed on every way out). A failing evaluation is graph_eval_failed naming `rev`."""
    from . import graph
    with graph.base_checkout(config.repo, commit) as (tree, _):
        try:
            return graph.load(tree)
        except AriadneError as e:
            if e.code != "graph_eval_failed":
                raise
            raise AriadneError(e.code, t("diff.eval_failed_at", rev=rev, error=e.message))


def _read_cached(path: Path) -> dict | None:
    from .graph import validate
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        validate(doc)
        return doc
    except FileNotFoundError:
        return None
    except (OSError, ValueError, AriadneError):
        try:
            path.unlink()  # corrupt or of another shape: evaluate again
        except OSError:
            pass
        return None


def _write_cached(path: Path, doc: dict) -> None:
    """Atomically (a temporary file and a rename); then keep the REV_CACHE_KEEP newest.
    Best effort: a cache that cannot be written does not fail the command."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        entries = sorted((p for p in path.parent.glob("*.json")), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in entries[REV_CACHE_KEEP:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def graph_of_rev(config, rev: str) -> tuple[dict, dict]:
    """(graph, {"rev", "commit"}) of a revision of the flake, from the per-revision cache
    when it has it. Raises diff_unknown_rev, graph_base_needs_git, graph_eval_failed…"""
    commit = _commit(config.repo, rev)
    path = rev_cache_path(commit, _lock_key(config.repo, commit))
    doc = _read_cached(path)
    if doc is None:
        doc = _graph_at(config, commit, rev)
        _write_cached(path, doc)
    return doc, {"rev": rev, "commit": commit}


def _between_revs(config, revs: list[str]) -> tuple[dict, dict, dict]:
    from . import graph
    before, b = graph_of_rev(config, revs[0])
    if len(revs) == 2:
        after, a = graph_of_rev(config, revs[1])
    else:  # the working tree as it is on disk; it refreshes cache_dir/graph.json (§1.1)
        after, a = graph.evaluate(config), {"rev": None, "commit": None}
    return before, after, {"before": b, "after": a}


def _diff_cmd(args) -> int:
    if bool(args.graphs) == bool(args.revs) or len(args.revs) > 2:
        args._parser.error(t("diff.usage"))
    revs = None
    if args.graphs:
        before, after = (_read(p) for p in args.graphs)
    else:
        before, after, revs = _between_revs(load_config(args.flake), args.revs)
    if args.host is not None and args.host not in before["hosts"] and args.host not in after["hosts"]:
        known = sorted(set(before["hosts"]) | set(after["hosts"]))
        raise AriadneError("graph_unknown_host", t("graph.unknown_host", host=args.host, hosts=", ".join(known)))
    d = diff(before, after, args.host)
    d["revs"] = revs
    if args.json:
        emit(d)
    else:
        print(render(d), end="")
    return 0


def register(sub) -> None:
    p = sub.add_parser("diff", help=t("diff.cmd"))
    p.add_argument("revs", nargs="*", metavar="REV", help=t("diff.opt_revs"))
    p.add_argument("--graphs", nargs=2, metavar=("BEFORE", "AFTER"), help=t("diff.opt_graphs"))
    p.add_argument("--host", help=t("diff.opt_host"))
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_diff_cmd, _parser=p)
