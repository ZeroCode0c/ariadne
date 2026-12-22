"""`ariadne ops infer` (docs/SPEC.md §1.6, "Inferring ops"): the ops that turn one
revision of a spec file into another, for changes that carry no `Ariadne-Op` trailers
(edits by hand, by a viewer, by `spec` forwarded without its `ops`).

`infer_file(path, before, after)` is pure: it parses both texts, works out the ops from
the difference of their data, and calls the result exact only when applying those ops
with `ops.apply` (the file step of `spec`) to `before` gives `after` byte for byte.
`run(repo, base, paths, staged)` reads the two sides from Git (and the working tree) and
never writes.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from . import ops, tomledit
from .core import SCHEMA, AriadneError, emit, load_config, t

# Top-level keys that are not primitive tables (SPEC §2.2: frame keys and reserved names).
FRAME = ops.RESERVED
LIST_OPS = {ops.USE_KEY: ("attach", "detach"), ops.OFF_KEY: ("off", "on")}

# Why a file's change is not (exactly) its ops. In the order a reader checks them.
DELETED, BAD_FILE, NO_TARGET = "deleted", "bad_file", "no_target"
FRAME_KEY, SHAPE, REORDER = "frame", "shape", "reorder"
CANNOT_APPLY, DATA, FORMAT = "cannot_apply", "data", "format"


class _Inexact(Exception):
    def __init__(self, code: str, **params):
        super().__init__(code)
        self.code, self.params = code, params


def _reason(code: str, **params) -> dict:
    return {"code": code, "message": t(f"ops.infer_{code}", **params)}


def _same(a, b) -> bool:
    """Equal TOML values, type for type (`1` is not `1.0` nor `true`)."""
    def k(v):
        return json.dumps(v, sort_keys=True, default=lambda x: f"<{type(x).__name__}>{x}")
    return k(a) == k(b)


def _strings(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _edit_list(old: list, new: list) -> tuple[list, list] | None:
    """(removed, added) such that appending the added items and removing the others, as
    `add`/`remove` do (each item at most once), turns `old` into `new`; None when no
    such edits give `new`'s order (or its repeats)."""
    removed = [x for i, x in enumerate(old) if x not in new and x not in old[:i]]
    added = [x for i, x in enumerate(new) if x not in old and x not in new[:i]]
    got = [x for x in old if x not in removed]
    for x in added:
        if x not in got:
            got.append(x)
    return (removed, added) if got == new else None


def _norm(data: dict) -> dict:
    """The data as the compiler reads it: an empty table is no table, and a `[take]`
    entry is the set of its roles, whether written as a string or a list, in any order."""
    out = {k: v for k, v in data.items() if not (isinstance(v, dict) and not v)}
    take = out.get(ops.TAKE_KEY)
    if isinstance(take, dict):  # roles are a set: neither their shape nor their order counts
        out[ops.TAKE_KEY] = {s: (sorted(set(r)) if (r := ops.roles_of(v)) is not None else v) for s, v in take.items()}
    return out


def _infer_ops(target: str, old: dict, new: dict, *, created: bool = False,
               subtables: set | frozenset = frozenset()) -> tuple[list[dict], list[tuple[str, dict]]]:
    """The ops from data `old` to data `new`, and the reasons (code, params) for every
    part of the difference they cannot express, in file order. `created`: the file did
    not exist before (a new set file starts with `new-set`). `subtables`: the `[P.S]`
    headers of the new text (a map written that way is edited key by key)."""
    out, why = [], []
    kind = target.split(":", 1)[0]
    D = ops.DESCRIPTION_KEY
    framed = (ops.USE_KEY, ops.OFF_KEY) + ((D,) if kind == "set" else ())  # top-level keys ops write
    tabled = (ops.TAKE_KEY,) if kind == "host" else ()  # frame tables ops write

    def op(name, *args):
        out.append(ops.canonical(name, target, list(args)))

    # 0. a new set file: new-set, with its description when that is the file's first key
    described = False
    if kind == "set" and created:
        desc = new.get(D)
        if isinstance(desc, str) and desc and next(iter(new), None) == D:
            op("new-set", desc)
            described = True
        else:
            op("new-set")
    # 1. the frame: `use`, `off` (and a set's `description`), then every other frame key
    order = list(new)  # in the order the new file has them (a new key lands last)
    for k in sorted(framed, key=lambda k: order.index(k) if k in order else len(order)):
        if k == D:
            a, b = old.get(D), new.get(D)
            if described or _same(a, b):
                continue
            if b is None or isinstance(b, str):
                if b == "":
                    why.append((DATA, {}))  # an empty TEXT removes the key
                op("describe", b or "")
            else:
                why.append((SHAPE, {"ref": D}))
            continue
        a, b = old.get(k, []), new.get(k, [])
        if _same(a, b):
            continue
        if not (_strings(a) and _strings(b)):
            why.append((SHAPE, {"ref": k}))
            continue
        if k in new and not b:  # `use = []`: detaching the last name drops the key
            why.append((DATA, {}))
        edits = _edit_list(a, b)
        if edits is None:
            why.append((REORDER, {"ref": k}))
            continue
        adding, dropping = LIST_OPS[k]
        for x in edits[1]:  # adds first: a list never empties on the way, so its line stays
            op(adding, x)
        for x in edits[0]:
            op(dropping, x)
    keys = list(new) + [k for k in old if k not in new]
    for k in keys:
        if k in framed or k in tabled or _same(old.get(k), new.get(k)):
            continue
        if k in FRAME:
            why.append((FRAME_KEY, {"ref": k}))
        elif not all(isinstance(side.get(k, {}), dict) for side in (old, new)) or not tomledit.BARE_KEY.match(k):
            why.append((SHAPE, {"ref": k}))
    # 2. primitive tables: first those the new file drops (their header goes, before a
    # new table lands at the end), then the new file's, in its order
    gone = [k for k in old if k not in new]
    for prim in gone + list(new):
        a, b = old.get(prim, {}), new.get(prim, {})
        if prim in tabled:  # a host's [take]: take each role gained, then untake each lost
            if not isinstance(a, dict) or not isinstance(b, dict):
                why.append((SHAPE, {"ref": prim}))
                continue
            for set_ in list(b) + [x for x in a if x not in b]:
                ra, rb = ops.roles_of(a.get(set_)), ops.roles_of(b.get(set_))
                ref = f"{prim}.{set_}"
                if _same(a.get(set_), b.get(set_)) or ra == rb:
                    continue  # the same roles (another shape is only `format`)
                if ra is None or rb is None or not tomledit.BARE_KEY.match(set_) or not all(rb):
                    why.append((SHAPE, {"ref": ref}))
                    continue
                # Roles are a set to the compiler: what is gained and lost, whatever the
                # order (another order is only `format`).
                for role in dict.fromkeys(r for r in rb if r not in ra):
                    op("take", set_, role)
                for role in dict.fromkeys(r for r in ra if r not in rb):
                    op("untake", set_, role)
            continue
        if prim in FRAME or not isinstance(a, dict) or not isinstance(b, dict) or not tomledit.BARE_KEY.match(prim):
            continue
        unsets = []
        for slot in list(b) + [s for s in a if s not in b]:
            x, y = a.get(slot), b.get(slot)
            ref = f"{prim}.{slot}"
            if _same(x, y):
                continue
            if not tomledit.BARE_KEY.match(slot):
                why.append((SHAPE, {"ref": ref}))
                continue
            if y is None:
                unsets.append(ref)
                continue
            if isinstance(y, dict) and y and (isinstance(x, dict) and x or (x is None and ref in subtables)):
                _map_ops(ref, x or {}, y, op, why)  # a map: key by key
                continue
            try:
                literal = tomledit.format_value(y)
            except tomledit.TomlEditError:
                why.append((SHAPE, {"ref": ref}))
                continue
            if isinstance(x, list) and isinstance(y, list) and _strings(x) and _strings(y) or (x is None and _strings(y) and y):
                edits = _edit_list(x or [], y)
                if edits is not None:
                    for item in edits[1]:
                        op("add", ref, item)
                    for item in edits[0]:
                        op("remove", ref, item)
                    continue
                if sorted(x or []) == sorted(y):
                    why.append((REORDER, {"ref": ref}))
                    continue
            op("set", ref, literal)
        for ref in unsets:  # after the table's other edits: an emptied table would move
            op("unset", ref)
    return out, why


def _map_ops(ref: str, x: dict, y: dict, op, why: list) -> None:
    """set PRIMITIVE.SLOT.KEY for each key gained or changed (in the new order), then
    unset for each key lost: the map never empties on the way."""
    for k in list(y):
        if _same(x.get(k), y[k]) and k in x:
            continue
        try:
            literal = tomledit.format_value(y[k])
        except tomledit.TomlEditError:
            literal = None
        if not tomledit.BARE_KEY.match(k) or literal is None:
            why.append((SHAPE, {"ref": f"{ref}.{k}"}))
            continue
        op("set", f"{ref}.{k}", literal)
    for k in x:
        if k not in y:
            if not tomledit.BARE_KEY.match(k):
                why.append((SHAPE, {"ref": f"{ref}.{k}"}))
                continue
            op("unset", f"{ref}.{k}")


def infer_file(path: str, before: bytes | None, after: bytes | None) -> dict:
    """{"file", "ops", "exact", "reason"} for one spec file between two contents (None:
    absent). `ops` are what could be inferred; only an exact file's ops reproduce it."""
    doc = {"file": path, "ops": [], "exact": False, "reason": None}
    if before == after:
        return {**doc, "exact": True}
    target = ops.target_of(path)
    if after is None:
        if target is not None and target.startswith("set:"):  # a set file gone: rm-set, exactly
            return {**doc, "ops": [ops.canonical("rm-set", target, [])], "exact": True}
        return {**doc, "reason": _reason(DELETED, path=path)}
    if target is None:
        return {**doc, "reason": _reason(NO_TARGET, path=path)}
    try:
        texts = [None if b is None else b.decode("utf-8") for b in (before, after)]
        old, new = (tomllib.loads(x or "") for x in texts)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        return {**doc, "reason": _reason(BAD_FILE, path=path, error=str(e))}
    found, why = _infer_ops(target, old, new, created=before is None, subtables=tomledit.tables(texts[1]))
    doc["ops"] = found
    if why:
        code, params = why[0]
        return {**doc, "reason": _reason(code, **params)}
    try:
        replayed, _ = ops.apply_all({path: texts[0]}, found)
    except ops.ReplayError as e:
        return {**doc, "reason": _reason(CANNOT_APPLY, error=e.message)}
    got = replayed.get(path)
    if got is not None and got.encode("utf-8") == after:
        return {**doc, "exact": True}
    if got is None or _norm(tomllib.loads(got)) != _norm(new):
        return {**doc, "reason": _reason(DATA)}
    return {**doc, "reason": _reason(FORMAT, path=path)}


def infer(files: list[tuple[str, bytes | None, bytes | None]]) -> tuple[list[dict], list[dict]]:
    """(per-file documents, every op of the exact files in file order)."""
    docs = [infer_file(p, a, b) for p, a, b in files]
    return docs, [o for d in docs if d["exact"] for o in d["ops"]]


# --- git (read only) -----------------------------------------------------------------

def _names(raw: bytes) -> list[str]:
    return [n for n in raw.decode("utf-8", "replace").split("\0") if n]


def changed(repo: Path, commit: str, staged: bool) -> list[str]:
    """The spec files that differ between `commit` and the index (`staged`) or the
    working tree (tracked changes, intent-to-add, deletions and untracked files)."""
    argv = ["diff", "--name-only", "--no-renames", "--relative", "-z"] + (["--cached"] if staged else [])
    names = set(_names(ops._git(repo, *argv, commit, "--")))
    if not staged:
        names |= set(_names(ops._git(repo, "ls-files", "--others", "--exclude-standard", "-z", "--", ".")))
    return sorted(n for n in names if ops.SPEC_FILE.match(n))


def _check_path(raw: str) -> str:
    p = raw.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if not ops.SPEC_FILE.match(p) or any(seg in (".", "..", "") for seg in p.split("/")):
        raise AriadneError("ops_bad_path", t("ops.infer_bad_path", path=raw))
    return p


def run(repo: Path, base: str = "HEAD", paths: list[str] | None = None, *, staged: bool = False) -> dict:
    prefix = ops._prefix(repo)
    try:
        commit = ops._git(repo, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}").decode().strip()
    except AriadneError as e:
        raise AriadneError("ops_bad_revision", t("ops.bad_revision", rev=base, error=e.message))
    names = changed(repo, commit, staged)
    wanted = sorted({_check_path(p) for p in paths}) if paths else names
    before = ops._blobs(repo, prefix, commit, wanted)
    if staged:  # a path the index does not change is as at the commit (intent-to-add: absent)
        moved = [p for p in wanted if p in set(names)]
        index = ops._blobs(repo, prefix, "", moved)
        after = {p: (index[p] if p in index else before[p]) for p in wanted}
    else:
        after = {p: ((repo / p).read_bytes() if (repo / p).is_file() else None) for p in wanted}
    docs, all_ops = infer([(p, before[p], after[p]) for p in wanted])
    return {"schema": SCHEMA, "op": "infer", "version": ops.VERSION, "base": {"rev": base, "commit": commit},
            "files": docs, "ops": all_ops}


def cmd(args) -> int:
    doc = run(load_config(args.flake).repo, args.base or "HEAD", args.paths, staged=args.staged)
    if args.json:
        emit(doc)
        return 0
    for f in doc["files"]:
        flag = t("ops.infer_exact") if f["exact"] else t("ops.infer_not_exact", reason=f["reason"]["message"])
        print(f"{f['file']}  [{flag}]")
        for o in f["ops"]:
            print(f"  {ops._op_line(o)}")
    if not doc["files"]:
        print(t("ops.infer_none", rev=doc["base"]["rev"]))
    return 0
