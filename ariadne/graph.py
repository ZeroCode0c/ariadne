"""Configuration graph (docs/SPEC.md §1): what each machine is made of, why, and edits.

The flake publishes the graph as `ariadne.graph` (or, from before Ariadne had its own
name, `nixctl.graph`), schema 2 (docs/graph.schema.json): a catalog of primitives with their slots, the sets
(named groups of values), and per host every slot's value with the layers that produced
it. Ariadne reads it, shows it at any depth, explains a value, and edits the spec files
(TOML) behind it, keeping an edit only if the flake still compiles afterwards. Nothing
is applied: rebuilding stays with whoever manages the machines.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import tomllib
from contextlib import contextmanager, nullcontext
from datetime import date
from pathlib import Path

from . import ops as ops_, tomledit
# The op vocabulary (targets, ops and their arguments) is ops.py's: one definition for
# `spec`, `spec batch` and the ops recorded in commits (SPEC §1.6).
from .ops import OFF_KEY, OP_ARGS, USE_KEY, canonical_list, parse_target  # noqa: F401  (re-exported)
from .core import (SCHEMA, AriadneError, Config, emit, git_dirs, load_config, paths, repo_lock, run, sha256,
                   signals_raise, t)

# The flake output with the graph, in order: Ariadne's own, then the one nixctl named.
ATTRS = ("ariadne.graph", "nixctl.graph")
ATTR = ATTRS[0]
EVAL_TIMEOUT = 180
KINDS = ("host", "user", "user@host", "set")


# --- reading -----------------------------------------------------------------------

def _tail(text: str, n: int = 1500) -> str:
    text = text.strip()
    return text[-n:] if len(text) > n else text


LOCK_ENV = "ARIADNE_REFERENCE_LOCK_FILE"


def reference_lock() -> Path | None:
    """The lock file every evaluation reads instead of the flake's own flake.lock
    (SPEC §1: `--reference-lock-file PATH` or $ARIADNE_REFERENCE_LOCK_FILE), or None.
    A front end that keeps a machine's own lock outside the repo (nixctl) passes it, so
    the graph is evaluated with the same versions the machine builds with."""
    value = os.environ.get(LOCK_ENV, "").strip()
    if not value:
        return None
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise AriadneError("graph_bad_lock", t("graph.bad_lock", path=str(path)))
    return path


def _eval_argv(attr: str) -> list[str]:
    argv = ["nix", "eval", "--json", "--no-write-lock-file"]
    lock = reference_lock()
    if lock:
        argv += ["--reference-lock-file", str(lock)]
    return argv + [f".#{attr}"]


def load(config) -> dict:
    """Evaluate the flake's graph (the first of ATTRS it has). Raises AriadneError
    graph_unsupported | graph_eval_failed | graph_invalid | graph_bad_lock."""
    for attr in ATTRS:
        r = run(_eval_argv(attr), cwd=config.repo, timeout=EVAL_TIMEOUT)
        if r.ok or not ("does not provide attribute" in r.stderr and attr in r.stderr):
            break
    else:
        raise AriadneError("graph_unsupported", t("graph.unsupported", attr=" | ".join(ATTRS)))
    if not r.ok:
        err = r.stderr
        if r.timed_out:
            raise AriadneError("graph_eval_failed", t("graph.eval_timeout", seconds=EVAL_TIMEOUT))
        raise AriadneError("graph_eval_failed", t("graph.eval_failed", error=_tail(err) or "-"))
    try:
        doc = json.loads(r.stdout)
    except ValueError:
        raise AriadneError("graph_invalid", t("graph.invalid", what="JSON"))
    validate(doc)
    return doc


def cache_path() -> Path:
    return paths().cache_dir / "graph.json"


def write_cache(doc) -> None:
    """Keep cache_dir/graph.json equal to the last evaluated graph (§1.1), written
    atomically so a watcher never reads half a file. Best effort: a cache that cannot be
    written does not fail the command."""
    try:
        path = cache_path()
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def evaluate(config, loader=None) -> dict:
    """Evaluate the graph (through `load`, or `loader`) and refresh the cache."""
    doc = (loader or load)(config)
    write_cache(doc)
    return doc


def validate(doc) -> None:
    """The shape Ariadne relies on (§1.2). Raises AriadneError graph_invalid."""
    def need(ok, what):
        if not ok:
            raise AriadneError("graph_invalid", t("graph.invalid", what=what))
    need(isinstance(doc, dict), "document")
    need(doc.get("schema") == SCHEMA, f"schema {doc.get('schema')!r}, this ariadne reads {SCHEMA}")
    for key, kind in (("catalog", list), ("sets", dict), ("hosts", dict), ("files", dict), ("accepts", dict), ("frame_keys", dict)):
        need(isinstance(doc.get(key), kind), key)
    for k in KINDS:
        need(isinstance(doc["files"].get(k), str), f"files.{k}")
        need(isinstance(doc["accepts"].get(k), list), f"accepts.{k}")
    for p in doc["catalog"]:
        need(isinstance(p, dict) and isinstance(p.get("name"), str) and isinstance(p.get("slots"), dict), "catalog[]")
    for name, h in doc["hosts"].items():
        for key in ("ok", "errors", "warnings", "users", "use", "off", "active", "cuts", "sets", "values", "user_values"):
            need(key in h, f"hosts.{name}.{key}")


def nodes(doc) -> dict:
    """Every node name → (kind, level): sets, primitives and the nodes they own."""
    out = {name: ("set", None) for name in doc["sets"]}
    for name, st in doc["sets"].items():
        for role in st.get("roles", {}):
            out[f"{name}/{role}"] = ("role", None)  # a role's part: cut it, never use it
    for p in doc["catalog"]:
        out[p["name"]] = (p.get("kind"), p.get("level"))
        for o in p.get("owns", []):
            out[o["name"]] = (o.get("kind"), o.get("level"))
    return out


def catalog(doc) -> dict:
    return {p["name"]: p for p in doc["catalog"]}


def _value(v) -> str:
    return json.dumps(v, ensure_ascii=False)


def _nix_where(src: dict) -> str:
    """Where a Nix value is written: `file:line`, or just the file."""
    path, line = src.get("path") or "?", src.get("line")
    return f"{path}:{line}" if line is not None else path


def source_text(src: dict) -> str:
    kind = src.get("kind")
    if kind == "default":
        return t("graph.src.default")
    if kind == "file":
        return src.get("path", "?")
    if kind == "nix":
        return t("graph.src.nix", attr=src.get("attr", "?"), file=_nix_where(src))
    via = " → ".join(src.get("via") or [src.get("set", "?")])
    where = src.get("attached_in", "?")
    # Written only in the Nix spec: the attribute and where (SPEC §2.6).
    nix = t("graph.src.nix_suffix", attr=src["attr"], where=_nix_where(src)) if src.get("attr") else ""
    if kind == "role":  # read from the holders of a role (SPEC §2.7)
        return t("graph.src.role", role=src.get("role", "?"), slot=src.get("slot") or t("graph.src.role_name"),
                 hosts=", ".join(src.get("hosts") or []) or "-", via=via, file=where) + nix
    if src.get("role"):  # a value in a role's part
        return t("graph.src.role_part", role=src["role"], via=via, file=where) + nix
    if nix:
        return t("graph.src.set_nix", via=via, file=where, attr=src["attr"], where=_nix_where(src))
    return t("graph.src.set", via=via, file=where)


def used_by(doc) -> dict:
    """set name -> where it is attached, directly or through other sets."""
    out: dict[str, list] = {name: [] for name in doc["sets"]}
    for host, h in doc["hosts"].items():
        for s in h["sets"]:
            out.setdefault(s["name"], []).append({"host": host, "user": None, "via": s["via"], "attached_in": s["attached_in"]})
        for user, u in h["user_values"].items():
            for s in u.get("sets", []):
                if s["attached_in"] == h.get("file"):
                    continue  # the host's own sets reach its users too: counted once, above
                out.setdefault(s["name"], []).append({"host": host, "user": user, "via": s["via"], "attached_in": s["attached_in"]})
    return out


def _slot(doc, host: str, ref: str, user: str | None):
    """(primitive, slot, catalog slot, resolved value or None, user) for `primitive.slot`."""
    if host not in doc["hosts"]:
        raise AriadneError("graph_unknown_host", t("graph.unknown_host", host=host, hosts=", ".join(sorted(doc["hosts"]))))
    prim, _, slot = ref.partition(".")
    cat = catalog(doc)
    if prim not in cat:
        raise AriadneError("graph_unknown_primitive", t("graph.unknown_primitive", name=prim, names=", ".join(sorted(cat))))
    if slot not in cat[prim]["slots"]:
        raise AriadneError("graph_unknown_slot", t("graph.unknown_slot", primitive=prim, name=slot,
                                                   names=", ".join(sorted(cat[prim]["slots"]))))
    meta = cat[prim]["slots"][slot]
    h = doc["hosts"][host]
    if meta.get("scope") == "host":
        return prim, slot, meta, h["values"].get(prim, {}).get(slot), None
    users = h["users"]
    if user is None:
        if len(users) != 1:
            raise AriadneError("graph_need_user", t("graph.need_user", users=", ".join(users) or "-"))
        user = users[0]
    if user not in h["user_values"]:
        raise AriadneError("graph_unknown_user", t("graph.unknown_user", user=user, host=host, users=", ".join(users) or "-"))
    return prim, slot, meta, h["user_values"][user]["values"].get(prim, {}).get(slot), user


# --- views ---------------------------------------------------------------------------

def _overview(doc) -> str:
    lines = [t("graph.title", hosts=len(doc["hosts"]), primitives=len(doc["catalog"]), sets=len(doc["sets"]))]
    width = max((len(h) for h in doc["hosts"]), default=4)
    for name in sorted(doc["hosts"]):
        h = doc["hosts"][name]
        state = t("graph.ok") if h["ok"] else t("graph.n_errors", n=len(h["errors"]))
        line = t("graph.line", users=", ".join(h["users"]) or "-", sets=", ".join(h["use"]) or "-",
                 on=", ".join(sorted(h["active"])) or "-")
        if h["cuts"]:
            line += "   " + t("graph.cut_list", names=", ".join(sorted({c["node"] for c in h["cuts"]})))
        lines.append(f"  {name:<{width}}  {state:<10}  " + line)
    users = used_by(doc)
    if doc["sets"]:
        lines.append(t("graph.sets_header"))
        for name in sorted(doc["sets"]):
            where = sorted({u["host"] + (f" ({u['user']})" if u["user"] else "") for u in users.get(name, [])})
            lines.append(f"  {name}: " + (", ".join(where) if where else t("graph.unused")))
    return "\n".join(lines + _suggestions(doc) + _conformance(doc))


def _conformance(doc) -> list[str]:
    c = doc.get("conformance")
    if not c:
        return []
    kinds = ", ".join(f"{k} {n}" for k, n in sorted(c.get("by_kind", {}).items()))
    lines = [t("graph.conformance", files=c["files"], in_primitives=c["in_primitives"], pending=c["pending"],
               debt=c["debt"], kinds=kinds or "-")]
    # Each pending file with its age. A count alone reads as a score, and a score of
    # "1 pending, debt 0" reads as finished: one entry sat there 157 days looking exactly
    # like that. The clock is the point (P4).
    today = date.today()
    for e in sorted(c.get("pending_files", []), key=lambda e: (e.get("since") or "", e["file"])):
        since = e.get("since")
        age = ""
        if since:
            try:
                age = t("graph.pending_age", date=since, days=(today - date.fromisoformat(since)).days)
            except ValueError:
                age = t("graph.pending_since_raw", date=since)
        else:
            age = t("graph.pending_no_date")
        lines.append(t("graph.pending_entry", file=e["file"], kind=e.get("kind", "-"), age=age))
    # Legacy nodes (SPEC §2.2): only said when there are some, or files they are made of.
    if c.get("legacy") or c.get("in_legacy"):
        lines.append(t("graph.conformance_legacy", n=c.get("legacy", 0), legacy=c.get("legacy", 0),
                       in_legacy=c.get("in_legacy", 0), debt=c.get("legacy_debt", 0)))
    return lines


def _suggestions(doc) -> list[str]:
    found = doc.get("suggestions") or []
    return ([t("graph.suggestions_header")] + ["  " + x["message"] for x in found]) if found else []


def _problems(h) -> list[str]:
    lines = []
    for e in h["errors"]:
        lines.append("  " + e["message"].replace("\n", "\n  "))
    for w in h["warnings"]:
        lines.append("  " + t("graph.warning", message=w["message"]))
    return lines


def _host_view(doc, host: str) -> str:
    h = doc["hosts"][host]
    cat = catalog(doc)
    state = t("graph.ok") if h["ok"] else t("graph.n_errors", n=len(h["errors"]))
    lines = [f"{host}  ({h.get('file', '?')})  {state}",
             t("graph.users", users=", ".join(h["users"]) or "-")]
    lines.append(t("graph.uses", names=", ".join(h["use"]) or "-"))
    if h["sets"]:
        lines.append(t("graph.host_sets", sets=", ".join(" → ".join(s["via"]) for s in h["sets"])))
    lines += _edge_lines(h)
    for user, u in sorted(h["user_values"].items()):
        if u.get("use"):
            lines.append(t("graph.user_uses", user=user, names=", ".join(u["use"])))
        if u.get("cuts") or u.get("deviations"):
            lines += ["  " + x for x in _edge_lines(u, user)]
    lines.append(t("graph.on"))
    users_on = {n for u in h["user_values"].values() for n in u.get("active", [])}
    shown = [p for p in sorted(cat) if p in h["active"] or p in users_on]
    for prim in shown:
        lines.append(f"  {prim}  ({cat[prim].get('kind', '?')})")
        for o in cat[prim].get("owns", []):
            mark = t("graph.is_on") if o["name"] in h["active"] or o["name"] in users_on else t("graph.is_off")
            lines.append(f"    {o['name']}  ({o.get('kind', '?')}, {mark})")
        lines += _slot_lines(cat[prim], h, None)
    off = [p for p in sorted(cat) if p not in shown]
    lines.append(t("graph.off", names=", ".join(off) or "-"))
    return "\n".join(lines + _problems(h))


def _edge_lines(x, user=None) -> list[str]:
    """What this host (or user) does differently from what it uses: cuts and own values."""
    out = []
    for c in x.get("cuts", []):
        out.append(t("graph.cut_here", node=c["node"], via=" → ".join(c["via"]), file=c["file"]))
    for d in x.get("deviations", []):
        ref = f"{d['ref']}.{d['key']}" if "key" in d else d["ref"]  # one key of a `keys` map
        out.append(t("graph.deviation", ref=ref, value=_value(d["value"]), set=d["set"],
                     set_value=_value(d["set_value"]), file=d["file"]))
    return out


def _winner(r) -> dict | None:
    wins = [layer for layer in r.get("layers", []) if layer.get("wins")]
    return wins[-1] if wins else None


def _slot_lines(entry, h, only_slot) -> list[str]:
    lines = []
    for slot, meta in sorted(entry["slots"].items()):
        if only_slot and slot != only_slot:
            continue
        if meta.get("scope") == "host":
            r = h["values"].get(entry["name"], {}).get(slot)
            if r is not None:
                lines.append(_slot_line(slot, r, meta))
        else:
            for user, u in sorted(h["user_values"].items()):
                r = u["values"].get(entry["name"], {}).get(slot)
                if r is not None:
                    lines.append(_slot_line(f"{user}: {slot}", r, meta))
    return lines


def _slot_line(label: str, r, meta) -> str:
    if not r.get("defined"):
        return f"    {label} = " + t("graph.undefined")
    if meta.get("merge") == "union":
        n = sum(1 for layer in r["layers"] if layer["value"])
        origin = t("graph.joined", n=n) if n else t("graph.joined_none")
    elif _merges_keys(meta):
        n = sum(1 for layer in r["layers"] if layer.get("keys"))
        origin = t("graph.keys_from", n=n) if n else t("graph.joined_none")
    else:
        w = _winner(r)
        origin = source_text(w["source"]) if w else "-"
    return f"    {label} = {_value(r['value'])}    ← {origin}"


def _primitive_view(doc, host: str, prim: str) -> str:
    cat = catalog(doc)
    if prim not in cat:
        raise AriadneError("graph_unknown_primitive", t("graph.unknown_primitive", name=prim, names=", ".join(sorted(cat))))
    entry, h = cat[prim], doc["hosts"][host]
    on = prim in h["active"]
    lines = [f"{host} / {prim}  ({entry.get('kind', '?')}, {entry.get('path', '?')})  " + (t("graph.is_on") if on else t("graph.is_off"))]
    if entry.get("description"):
        lines.append("  " + entry["description"].strip())
    for slot, meta in sorted(entry["slots"].items()):
        lines.append(f"  {slot}: " + t("graph.slot_meta", scope=meta.get("scope"), type=meta.get("type"),
                                          merge=meta.get("merge")))
        if meta.get("description"):
            lines.append("    " + meta["description"].strip().replace("\n", " "))
        lines += _slot_lines(entry, h, slot)
    return "\n".join(lines)


def _sets_view(doc) -> str:
    users = used_by(doc)
    lines = []
    for name, s in sorted(doc["sets"].items()):
        lines.append(f"{name}  ({s.get('path', '?')})" + (f": {s['description']}" if s.get("description") else ""))
        if s.get("use"):
            lines.append("  " + t("graph.includes", names=", ".join(s["use"])))
        if s.get("off"):
            lines.append("  " + t("graph.set_cuts", names=", ".join(s["off"])))
        for prim, slots in sorted((s.get("values") or {}).items()):
            for slot, v in sorted(slots.items()):
                lines.append(f"  {prim}.{slot} = {_value(v)}")
        where = users.get(name, [])
        if where:
            for u in where:
                who = u["host"] + (f" ({u['user']})" if u["user"] else "")
                lines.append("  " + t("graph.used_in", who=who, via=" → ".join(u["via"]), file=u["attached_in"]))
        else:
            lines.append("  " + t("graph.unused"))
        for u in s.get("used_by", []):
            if u.get("cuts"):
                who = u["host"] + (f" ({u['user']})" if u.get("user") else "")
                lines.append("  " + t("graph.cut_by", who=who, names=", ".join(u["cuts"])))
    return "\n".join(lines + _suggestions(doc)) if lines else t("graph.no_sets")


def _graph_cmd(args) -> int:
    doc = evaluate(load_config(args.flake))
    if args.sets:
        if args.json:
            emit({"schema": SCHEMA, "sets": doc["sets"], "used_by": used_by(doc), "suggestions": doc.get("suggestions", [])})
        else:
            print(_sets_view(doc))
        return 0
    if args.host is None:
        if args.json:
            emit(doc)
        else:
            print(_overview(doc))
        return 0 if all(h["ok"] for h in doc["hosts"].values()) else 1
    if args.host not in doc["hosts"]:
        raise AriadneError("graph_unknown_host", t("graph.unknown_host", host=args.host, hosts=", ".join(sorted(doc["hosts"]))))
    h = doc["hosts"][args.host]
    if args.primitive is None:
        if args.json:
            emit({"schema": SCHEMA, "host": args.host, **h})
        else:
            print(_host_view(doc, args.host))
    else:
        if args.json:
            cat = catalog(doc)
            if args.primitive not in cat:
                raise AriadneError("graph_unknown_primitive", t("graph.unknown_primitive", name=args.primitive,
                                                                names=", ".join(sorted(cat))))
            emit({"schema": SCHEMA, "host": args.host, "primitive": cat[args.primitive],
                  "active": args.primitive in h["active"],
                  "values": h["values"].get(args.primitive, {}),
                  "user_values": {u: v["values"].get(args.primitive, {}) for u, v in h["user_values"].items()}})
        else:
            print(_primitive_view(doc, args.host, args.primitive))
    return 0 if h["ok"] else 1


def _check_cmd(args) -> int:
    doc = evaluate(load_config(args.flake))
    ok = all(h["ok"] for h in doc["hosts"].values())
    if args.json:
        emit({"schema": SCHEMA, "ok": ok, "hosts": {n: {k: h[k] for k in ("ok", "errors", "warnings")} for n, h in doc["hosts"].items()},
              "suggestions": doc.get("suggestions", []), "conformance": doc.get("conformance")})
    else:
        for name in sorted(doc["hosts"]):
            h = doc["hosts"][name]
            state = t("graph.ok") if h["ok"] else t("graph.n_errors", n=len(h["errors"]))
            print(f"{name}: {state}" + (f", {t('graph.n_warnings', n=len(h['warnings']))}" if h["warnings"] else ""))
            for line in _problems(h):
                print(line)
        for line in _suggestions(doc) + _conformance(doc):
            print(line)
    return 0 if ok else 1


def _code_only(text: str) -> str:
    """The text without `#` comments, the way the compiler's `codeOf` reads a half."""
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def _uses_cmd(args) -> int:
    """Which halves name something: the question `explain` cannot answer.

    `explain` says who *gives* a value. The opposite — who *consumes* this — had no verb,
    and the answer decides whether a thing can be moved: before dropping a global override
    of `python3`, what mattered was which halves actually used it. `grep` finds the text but
    does not attribute it to a primitive, which is the part that turns a list of files into
    an answer.

    Textual and deliberately shallow: it matches the name as a whole word in code (comments
    dropped), so it neither understands Nix nor follows indirection. Treat it as a lead.
    """
    cfg = load_config(args.flake)
    doc = evaluate(cfg)
    root = Path(cfg.repo)
    # A whole word, but a leading dot is how a package is written (`pkgs.ripgrep`), so it
    # must NOT block the match — only another name character does.
    word = re.compile(r"(?<![A-Za-z0-9_\-])" + re.escape(args.name) + r"(?![A-Za-z0-9_\-])")
    rows = []
    for p in doc.get("catalog", []):
        rel = p.get("path")
        if not rel:
            continue
        base = root / rel
        if not base.is_dir():
            continue
        for f in sorted(base.rglob("*.nix")):
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if word.search(_code_only(text)):
                rows.append({"primitive": p["name"], "kind": p.get("kind") or "",
                             "file": str(f.relative_to(root))})
    if args.json:
        emit({"schema": SCHEMA, "name": args.name, "textual": True, "uses": rows})
        return 0
    if not rows:
        print(t("graph.uses_none", name=args.name))
        return 0
    print(t("graph.uses_title", name=args.name, n=len(rows)))
    fw = max(len(r["file"]) for r in rows)
    pw = max(len(r["primitive"]) for r in rows)
    kw = max(len(r["kind"]) for r in rows)
    for r in rows:
        print(f"  {r['file']:<{fw}}  ({r['primitive']:<{pw}} {r['kind']:<{kw}})")
    print(t("graph.uses_textual"))
    return 0


def _disconnected_cmd(args) -> int:
    """What is in the catalog and in use on no machine, and whether that was on purpose.

    Disconnecting is not deleting (DESIGN §18): a node leaves `use` and its code and its
    catalog entry stay, so it can come back. The cost is that a decision and an oversight
    look identical — unless the decision is written under [disconnected]. This lists both,
    the undeclared ones first, because those are the ones to look at.
    """
    doc = evaluate(load_config(args.flake))
    rows = doc.get("disconnected", [])
    if args.json:
        emit({"schema": SCHEMA, "disconnected": rows})
        return 0
    if not rows:
        print(t("graph.disconnected_none"))
        return 0
    name_w = max(len(r["name"]) for r in rows)
    kind_w = max(len(r.get("kind") or "") for r in rows)
    today = date.today()
    print(t("graph.disconnected_title", n=len(rows)))
    for r in sorted(rows, key=lambda r: (bool(r.get("declared")), r["name"])):
        since, why = r.get("since") or "", r.get("why") or ""
        when = since or "—"
        if since:
            try:
                when = t("graph.disconnected_since", date=since,
                         days=(today - date.fromisoformat(since)).days)
            except ValueError:  # not a date: show it as written rather than hide it
                when = since
        print(f"  {r['name']:<{name_w}}  {(r.get('kind') or ''):<{kind_w}}  {when}"
              + (f"  {why}" if why else f"  {t('graph.disconnected_undeclared')}"))
    return 0


def _explain_cmd(args) -> int:
    doc = evaluate(load_config(args.flake))
    prim, slot, meta, r, user = _slot(doc, args.host, args.slot, args.user)
    h = doc["hosts"][args.host]
    active = prim in (h["user_values"][user].get("active", []) if user else h["active"])
    if args.json:
        emit({"schema": SCHEMA, "host": args.host, "user": user, "primitive": prim, "slot": slot,
              "scope": meta.get("scope"), "merge": meta.get("merge"), "type": meta.get("type"),
              "active": active,
              "value": r.get("value") if r else None, "defined": bool(r and r.get("defined")),
              "layers": r.get("layers", []) if r else []})
        return 0
    who = t("graph.for_user", user=user) if user else ""
    print(t("graph.explain_title", ref=f"{prim}.{slot}", who=who, host=args.host,
            value=_value(r["value"]) if r and r.get("defined") else t("graph.undefined")))
    print("  " + t("graph.slot_meta", scope=meta.get("scope"), type=meta.get("type"), merge=meta.get("merge")))
    if not active:
        print("  " + t("graph.explain_off", primitive=prim))
    layers = r.get("layers", []) if r else []
    if not layers:
        print("  " + t("graph.no_layers"))
    if _merges_keys(meta):
        for line in _key_lines(r.get("value") if r and r.get("defined") else None, layers):
            print(line)
        print("  " + t("graph.explain_keys"))
        return 0
    for layer in layers:
        print(_layer_line(layer, layer.get("value"), layer.get("wins")))
    print("  " + (t("graph.explain_union") if meta.get("merge") == "union" else t("graph.explain_single")))
    return 0


def _layer_line(layer, value, wins, indent="  ") -> str:
    mark = "✓" if wins else "·"
    return f"{indent}{mark} {layer.get('level')}  {_value(value):<20}  {source_text(layer.get('source', {}))}"


def _key_lines(value, layers) -> list[str]:
    """A `keys` map, key by key: its value and every layer that gives the key, the one
    that decides it (its `keys` names it) marked; then the layers that give no key."""
    maps = [layer.get("value") if isinstance(layer.get("value"), dict) else {} for layer in layers]
    keys = sorted(set(value or {}) | {k for m in maps for k in m})
    lines = []
    for k in keys:
        lines.append(f"  {k} = " + (_value(value[k]) if isinstance(value, dict) and k in value else t("graph.undefined")))
        lines += [_layer_line(layer, m[k], k in (layer.get("keys") or []), "    ")
                  for layer, m in zip(layers, maps) if k in m]
    empty = [layer for layer, m in zip(layers, maps) if not m]
    if empty:
        lines.append("  " + t("graph.explain_no_key"))
        lines += [_layer_line(layer, layer.get("value"), False, "    ") for layer in empty]
    return lines


# --- editing -------------------------------------------------------------------------

def target_path(doc, kind: str, names: dict) -> str:
    hosts = doc["hosts"]
    if kind in ("host", "user@host") and names["host"] not in hosts:
        raise AriadneError("graph_unknown_host", t("graph.unknown_host", host=names["host"], hosts=", ".join(sorted(hosts))))
    if kind in ("user", "user@host"):
        hosting = sorted(h for h, v in hosts.items() if names["user"] in v["users"])
        if not hosting:
            raise AriadneError("graph_unknown_user", t("graph.user_not_hosted", user=names["user"]))
        if kind == "user@host" and names["host"] not in hosting:
            raise AriadneError("graph_unknown_user", t("graph.unknown_user", user=names["user"], host=names["host"],
                                                       users=", ".join(hosts[names["host"]]["users"]) or "-"))
    return (doc["files"][kind].replace("{host}", names.get("host", "")).replace("{user}", names.get("user", ""))
            .replace("{set}", names.get("set", "")))


def _check_slot(doc, kind: str, ref: str) -> tuple[str, str, dict]:
    prim, _, slot = ref.partition(".")
    cat = catalog(doc)
    if prim not in cat:
        raise AriadneError("graph_unknown_primitive", t("graph.unknown_primitive", name=prim, names=", ".join(sorted(cat))))
    if slot not in cat[prim]["slots"]:
        raise AriadneError("graph_unknown_slot", t("graph.unknown_slot", primitive=prim, name=slot,
                                                   names=", ".join(sorted(cat[prim]["slots"]))))
    meta = cat[prim]["slots"][slot]
    if meta.get("scope") not in doc["accepts"][kind]:
        where = [k for k in KINDS if meta.get("scope") in doc["accepts"][k] and k != "set"]
        raise AriadneError("graph_wrong_scope", t("graph.wrong_scope", ref=ref, scope=meta.get("scope"), kind=kind,
                                                  where=", ".join(f"{k}:… ({doc['files'][k]})" for k in where)))
    return prim, slot, meta


def _is_list(meta) -> bool:
    return meta.get("merge") == "union" or str(meta.get("type", "")).startswith("list of")


def _is_map(meta) -> bool:
    """An attribute set slot (`attrsOf …`, `attrs`; the compiler's type description)."""
    return "attribute set" in str(meta.get("type", ""))


def _merges_keys(meta) -> bool:
    """A map merged key by key (`merge = "keys"`, SPEC §2.2): every layer adds its keys."""
    return meta.get("merge") == "keys"


OWNED_KINDS = ("fragment", "effect")
CHANGED, ALREADY = "changed", "already"


def _read(full: Path) -> bytes | None:
    try:
        return full.read_bytes()
    except FileNotFoundError:
        return None


def _text(data: bytes) -> str:
    """A file's bytes as text the way `read_text` reads it (universal newlines)."""
    return data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


def _same(a, b) -> bool:
    """Equal TOML values, type for type (`true` is not `1`)."""
    def key(v):
        return json.dumps(v, sort_keys=True, default=str)
    return key(a) == key(b)


# --- sets and roles as the edits of a batch leave them -------------------------------

SET_NAME_BAD = re.compile(r"[/\\\x00-\x1f\x7f]")  # not in a set's name: a path, a control character


def _nix_set(doc, name: str) -> bool:
    """Does the Nix spec define (part of) set `name`?"""
    st = doc["sets"].get(name) or {}
    return bool((st.get("spec_files") or {}).get("nix")) or f"sets/{name}.toml" in (doc.get("nix_spec") or {})


def set_exists(doc, name: str, texts: dict | None = None) -> bool:
    """Is `name` a set, on the files as the edits before this one left them (`texts`,
    path → text or None)? The graph's sets, plus a set file an earlier edit created,
    minus one an earlier edit removed (unless the Nix spec defines it too)."""
    try:
        path = ops_.target_file(f"set:{name}")
    except ops_.OpError:
        return False
    if texts is not None and path in texts:
        return texts[path] is not None or _nix_set(doc, name)
    return name in doc["sets"]


def known_nodes(doc, texts: dict | None = None) -> dict:
    """nodes(doc) on the files as the edits before this one left them: a set created by an
    earlier edit is a node, one removed (with its roles' parts) is not."""
    known = nodes(doc)
    for path, text in (texts or {}).items():
        target = ops_.target_of(path)
        if not target or not target.startswith("set:"):
            continue
        name = target[len("set:"):]
        if set_exists(doc, name, texts):
            known.setdefault(name, ("set", None))
        elif known.get(name, ("",))[0] == "set":
            known.pop(name)
            for role in (doc["sets"].get(name) or {}).get("roles") or {}:
                known.pop(f"{name}/{role}", None)
    return known


def _spec_texts(repo: Path, texts: dict | None) -> dict:
    """Every spec file (SPEC §1.6 Files) on disk under `repo`, as the edits so far leave
    it: path → text (absent ones left out; unreadable ones too)."""
    paths = set()
    for pattern in ("hosts/*/host.toml", "users/*/user.toml", "users/*/on/*.toml", "sets/*.toml"):
        paths |= {f.relative_to(repo).as_posix() for f in repo.glob(pattern) if f.is_file()}
    paths |= set(texts or {})
    out = {}
    for path in sorted(paths):
        if not ops_.SPEC_FILE.match(path):
            continue
        if texts is not None and path in texts:
            text = texts[path]
        else:
            data = _read(repo / path)
            try:
                text = None if data is None else _text(data)
            except UnicodeDecodeError:
                text = None
        if text is not None:
            out[path] = text
    return out


def _names(v) -> list:
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def set_users(doc, name: str, *, repo: Path, texts: dict | None = None) -> list[dict]:
    """Who still uses set `name` (SPEC §1.4, `rm-set`): [{"file", "key", "name"} (+
    "attr" from the Nix spec)] for every spec file but its own that uses it, cuts it or
    one of its parts, or takes one of its roles, in TOML on disk (as the edits so far
    leave it) or in the Nix spec. Sorted by file and key."""
    own = f"sets/{name}.toml"
    found = {}

    def hit(file, key, what, attr=None):
        entry = {"file": file, "key": key, "name": what}
        if attr:
            entry["attr"] = attr
        found.setdefault((file, key, what), entry)

    def scan(file, data, attr=None):
        kind = (ops_.target_of(file) or ":").split(":", 1)[0]
        for n in _names(data.get(USE_KEY)):
            if n == name:
                hit(file, USE_KEY, n, attr)
        for n in _names(data.get(OFF_KEY)):
            if n == name or n.startswith(name + "/"):
                hit(file, OFF_KEY, n, attr)
        take = data.get(ops_.TAKE_KEY)
        if kind == "host" and isinstance(take, dict) and name in take:
            hit(file, ops_.TAKE_KEY, name, attr)
        roles = data.get("roles")
        if kind == "set" and isinstance(roles, dict):
            for role, part in roles.items():
                if isinstance(part, dict) and name in _names(part.get(USE_KEY)):
                    hit(file, f"roles.{role}.use", name, attr)

    for path, text in _spec_texts(repo, texts).items():
        if path == own:
            continue
        try:
            scan(path, tomllib.loads(text))
        except tomllib.TOMLDecodeError:
            continue  # a broken file is an error of its own; the evaluation reports it
    for path, entry in (doc.get("nix_spec") or {}).items():
        if path != own and isinstance(entry, dict):
            target = ops_.target_of(path)
            if target and target.startswith("set:") and not set_exists(doc, target[4:], texts):
                continue
            scan(path, {USE_KEY: entry.get("use"), OFF_KEY: entry.get("off"), ops_.TAKE_KEY: entry.get("take")},
                 entry.get("attr"))
    for other, st in doc["sets"].items():  # role parts as the graph merged them (no op edits them)
        if other == name or not set_exists(doc, other, texts):
            continue
        for role, part in (st.get("roles") or {}).items():
            if name in _names(part.get("use")):
                hit(st.get("path") or f"sets/{other}.toml", f"roles.{role}.use", name)
    return sorted(found.values(), key=lambda e: (e["file"], e["key"], e["name"]))


def _merged(path: str, data: dict, nix: dict, key: str) -> list:
    """A file's own list `key` joined with what the Nix spec gives the same file."""
    own = _names(data.get(key))
    return own + [n for n in _names((nix.get(path) or {}).get(key)) if n not in own]


def reaches_role(doc, host: str, set_name: str, role: str, texts: dict | None = None) -> bool:
    """Would `host` hold `set_name`/`role` if it took it: does its tree, on the files as
    the edits so far leave them, reach the set without cutting the role's part? The
    Python model of reachability (scope_heuristic.py, after walk.nix and roleSets), for
    `take` (SPEC §1.4): the compiler only warns for a take its tree does not reach."""
    from . import scope_heuristic
    w = scope_heuristic.world(doc)
    nix = doc.get("nix_spec") or {}
    for path, text in (texts or {}).items():
        target = ops_.target_of(path)
        if not target:
            continue
        kind, _, name = target.partition(":")
        try:
            data = {} if text is None else tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            continue
        if kind == "set":
            if not set_exists(doc, name, texts):
                w["sets"].pop(name, None)
                for part in [k for k, v in w["parts"].items() if v["set"] == name]:
                    w["parts"].pop(part)
            else:
                w["sets"][name] = {"use": _merged(path, data, nix, USE_KEY), "off": _merged(path, data, nix, OFF_KEY)}
        elif kind == "host" and name in w["hosts"]:
            w["hosts"][name]["use"] = _merged(path, data, nix, USE_KEY)
            w["hosts"][name]["off"] = _merged(path, data, nix, OFF_KEY)
    h = w["hosts"].get(host)
    if h is None:
        return True  # not a host the graph has: nothing to judge by (target_path refuses it anyway)
    h["take"] = set(h["take"]) | {(set_name, role)}
    return f"{set_name}/{role}" in scope_heuristic.reach(w, host, h["use"], h["off"])


def check_set_name(doc, name: str) -> None:
    """A name the compiler takes for a new set (SPEC §1.4, `new-set`): graph_bad_name |
    graph_name_taken."""
    if not name or name in (".", "..") or SET_NAME_BAD.search(name) or name in ops_.RESERVED:
        raise AriadneError("graph_bad_name", t("graph.bad_set_name", name=name, reserved=", ".join(ops_.RESERVED)))
    if name in catalog(doc):
        raise AriadneError("graph_name_taken", t("graph.name_taken", name=name, kind=catalog(doc)[name].get("kind", "?")))


def plan_edit(doc, op: str, target: str, ref: str | None, value=None, *, repo: Path, texts: dict | None = None,
              idempotent: bool = False) -> dict:
    """Work out an edit without writing it: {path, created, deleted, old, new, diff,
    status, old_sha256, sha256}. `texts` (path → text, None: absent) stands in for files
    an earlier edit of a batch already changed (their `old_sha256` is then None: the
    batch keeps the first); `created` says whether the file is absent on disk, `deleted`
    whether the edit removes it (`new` is then None). `status` is "changed", or
    "already" when `idempotent` and the file already says what the edit asks (then
    `new` is `old` and nothing is to be written); without `idempotent` that case is
    graph_noop."""
    kind, names = parse_target(target)
    if op in ops_.TARGET_KINDS and kind != ops_.TARGET_KINDS[op]:
        raise AriadneError("graph_bad_target", t("graph.op_target", op=op, kind=ops_.TARGET_KINDS[op], target=target))
    if op == "new-set":
        check_set_name(doc, names["set"])
    try:
        ops_.target_file(target)  # no `.` or `..` path segment, no backslash, in a name
    except ops_.OpError:
        raise AriadneError("graph_bad_target", t("graph.bad_target", target=target))
    path = target_path(doc, kind, names)
    full = repo / path
    if texts is not None and path in texts:
        old_text, old_sha, created = texts[path], None, not full.exists()
    else:
        data = _read(full)
        created, old_sha = data is None, sha256(data)
        try:
            old_text = None if data is None else _text(data)
        except UnicodeDecodeError as e:
            raise AriadneError("graph_bad_file", t("graph.bad_file", path=path, error=str(e)))
    old = "" if old_text is None else old_text
    parsed = {}

    def current() -> dict:
        if "data" not in parsed:
            try:
                parsed["data"] = tomllib.loads(old)
            except tomllib.TOMLDecodeError as e:
                raise AriadneError("graph_bad_file", t("graph.bad_file", path=path, error=str(e)))
        return parsed["data"]

    if op != "rm-set":
        current()
    # What the Nix spec gives this same file (SPEC §2.6): the CLI writes TOML only, so it
    # refuses to change, repeat or remove what Nix decides there.
    nix = (doc.get("nix_spec") or {}).get(path)

    def from_nix(what):
        raise AriadneError("graph_from_nix", t("graph.from_nix", what=what, attr=nix["attr"], file=_nix_where(nix)))

    def already(message):
        """The postcondition holds: graph_noop, or with `idempotent` an edit that writes nothing."""
        if not idempotent:
            raise AriadneError("graph_noop", message)
        return {"path": path, "created": False, "deleted": False, "old": old, "new": old_text, "diff": "",
                "status": ALREADY, "message": message, "old_sha256": old_sha, "sha256": old_sha}

    noop = None
    if op in ("new-set", "rm-set", "describe"):
        name = names["set"]
        exists = old_text is not None or set_exists(doc, name, texts)
        if op == "new-set":
            if exists:
                have = current().get(ops_.DESCRIPTION_KEY) if old_text is not None \
                    else (doc["sets"].get(name) or {}).get("description")
                if value is None or have == value:
                    return already(t("graph.set_there", name=name, path=path))
                raise AriadneError("graph_set_exists", t("graph.set_exists", name=name, path=path,
                                                         description=_value(have)))
            args = [] if value is None else [value]
        elif op == "rm-set":
            if not exists or (old_text is None and not _nix_set(doc, name)):
                return already(t("graph.set_not_there", name=name, path=path))
            if _nix_set(doc, name):
                st = (doc["sets"].get(name) or {}).get("spec_files") or {}
                raise AriadneError("graph_from_nix", t("graph.from_nix", what=f"set {name}",
                                                       attr=st.get("nix") or (nix or {}).get("attr") or f"sets.{name}",
                                                       file=_nix_where(nix) if nix else "-"))
            users = set_users(doc, name, repo=repo, texts=texts)
            if users:
                raise AriadneError("graph_set_in_use", t("graph.set_in_use", name=name, users="; ".join(
                    f"{u['file']} ({u['key']}: {u['name']})" for u in users)), used_in=users)
            args = []
        else:
            if not exists:
                raise AriadneError("graph_unknown_set", t("graph.unknown_set", name=name,
                                                          names=", ".join(sorted(doc["sets"])) or "-"))
            if nix and nix.get("description") is not None:
                from_nix("description")
            mine = current().get(ops_.DESCRIPTION_KEY)
            if not value:
                noop = t("graph.no_description", path=path)
            elif idempotent and mine == value:
                return already(t("graph.already_description", path=path))
            args = [value]
    elif op in ("take", "untake"):
        set_name, role = ref, value
        theirs = ((nix or {}).get("take") or {}).get(set_name) or []
        take = current().get(ops_.TAKE_KEY)
        mine = ops_.roles_of(take.get(set_name)) if isinstance(take, dict) else []
        if op == "take":
            if not set_exists(doc, set_name, texts):
                raise AriadneError("graph_unknown_set", t("graph.unknown_set", name=set_name,
                                                          names=", ".join(sorted(doc["sets"])) or "-"))
            declared = sorted(((doc["sets"].get(set_name) or {}).get("roles") or {})) \
                if set_name in doc["sets"] else []
            if role not in declared:
                raise AriadneError("graph_unknown_role", t("graph.unknown_role", set=set_name, role=role,
                                                           roles=", ".join(declared) or "-"))
            if role in theirs:
                from_nix(f"take.{set_name} = {role}")
            if mine is not None and role in mine:
                return already(t("graph.already_taken", set=set_name, role=role, path=path))
            if not reaches_role(doc, names["host"], set_name, role, texts):
                raise AriadneError("graph_role_unreached", t("graph.role_unreached", host=names["host"], set=set_name,
                                                             role=role))
        else:
            if role in theirs and role not in (mine or []):
                from_nix(f"take.{set_name} = {role}")
            noop = t("graph.not_taken", set=set_name, role=role, path=path)
        args = [set_name, role]
    elif op in ("attach", "detach", "off", "on"):
        name = value
        known = known_nodes(doc, texts)
        if name not in known:
            raise AriadneError("graph_unknown_node", t("graph.unknown_node", name=name, names=", ".join(sorted(known)) or "-"))
        key = USE_KEY if op in ("attach", "detach") else OFF_KEY
        listed = list(current().get(key, []))
        adding = op in ("attach", "off")
        if nix and name in nix.get(key, []) and (adding or name not in listed):
            from_nix(f"{key} = [{name}]")
        if adding:
            if kind == "set" and name == names["set"]:
                raise AriadneError("graph_self_include", t("graph.self_include", name=name))
            if op == "off" and kind in ("user", "user@host") and known[name][1] == "host":
                raise AriadneError("graph_wrong_scope", t("graph.user_cuts_host", name=name))
            if op == "attach" and known[name][0] in OWNED_KINDS:
                # Never on without its origin (DESIGN §2.2; the compiler's owned_in_use).
                origin = name.rpartition("/")[0]
                raise AriadneError("graph_owned_in_use", t("graph.owned_in_use", name=name, kind=known[name][0], origin=origin))
            noop = t("graph.already_listed", name=name, list=key, path=path)
        else:
            noop = t("graph.not_listed", name=name, list=key, path=path)
        args = [name]
    elif op in ("set", "unset") and ref.count(".") == 2:  # one key of a map slot
        slot_ref, _, k = ref.rpartition(".")
        prim, slot, meta = _check_slot(doc, kind, slot_ref)
        if not _is_map(meta):
            raise AriadneError("graph_not_a_map", t("graph.not_a_map", ref=slot_ref))
        data = current()
        whole = (data.get(prim) or {}).get(slot) if isinstance(data.get(prim), dict) else None
        mine = whole.get(k) if isinstance(whole, dict) else None
        theirs = ((nix or {}).get("values") or {}).get(prim, {}).get(slot)
        if _merges_keys(meta) and isinstance(theirs, dict):
            # Merged key by key: the TOML side joins Nix's per key (SPEC §2.6), so only
            # the keys Nix gives are Nix's.
            if k in theirs and (op == "set" or mine is None):
                from_nix(ref)
        # Otherwise a map is one value (`single`): Nix giving it decides it all, as for `set`.
        elif theirs is not None and (op == "set" or mine is None):
            from_nix(slot_ref)
        if op == "set":
            if idempotent and mine is not None and _same(mine, value):
                return already(t("graph.already_value", ref=ref, value=_value(value), path=path))
            try:
                args = [ref, tomledit.format_value(value)]
            except tomledit.TomlEditError as e:
                raise AriadneError("graph_cannot_edit", t("graph.cannot_edit", path=path, error=str(e)))
        else:
            args, noop = [ref], t("graph.not_in_file", ref=ref, path=path)
    else:
        prim, slot, meta = _check_slot(doc, kind, ref)
        data = current()
        mine = (data.get(prim) or {}).get(slot) if isinstance(data.get(prim), dict) else None
        theirs = ((nix or {}).get("values") or {}).get(prim, {}).get(slot)
        if theirs is not None:
            union = meta.get("merge") == "union"
            # A `keys` map joins Nix's key by key: a whole map sharing no key with it joins too.
            joins = _merges_keys(meta) and isinstance(theirs, dict) and isinstance(value, dict) and not set(value) & set(theirs)
            if (op == "set" and not union and not joins) or (op == "unset" and mine is None) \
                    or (op == "add" and value in theirs) or (op == "remove" and value in theirs and value not in (mine or [])):
                from_nix(f"{ref}" + (f" ({value})" if op in ("add", "remove") else ""))
        if op == "set":
            if idempotent and mine is not None and _same(mine, value):
                return already(t("graph.already_value", ref=ref, value=_value(value), path=path))
            try:
                args = [ref, tomledit.format_value(value)]
            except tomledit.TomlEditError as e:
                raise AriadneError("graph_cannot_edit", t("graph.cannot_edit", path=path, error=str(e)))
            noop = None  # `set` to the value the file has still rewrites the line (status changed)
        elif op == "unset":
            args, noop = [ref], t("graph.not_in_file", ref=ref, path=path)
        elif op in ("add", "remove"):
            if not _is_list(meta):
                raise AriadneError("graph_not_a_list", t("graph.not_a_list", ref=ref))
            args = [ref, value]
            noop = t("graph.already_in_list" if op == "add" else "graph.not_in_list", item=value, ref=ref, path=path)
        else:
            raise ValueError(op)
    # The file step is ops.apply, the one implementation of what an op does to a file's
    # text (SPEC §1.6): `spec`, `spec batch` and replaying commits all edit through it.
    canonical_op = {"v": ops_.VERSION, "op": op, "target": ops_.canonical_target(target), "args": args}
    try:
        new, status = ops_.apply(old_text, canonical_op)
    except ops_.OpError as e:
        if e.code == "ops_not_a_table":
            raise AriadneError("graph_not_a_map", t("graph.not_a_map", ref=ref.rpartition(".")[0]))
        if e.code == "ops_not_a_list":
            what = {"attach": USE_KEY, "detach": USE_KEY, "off": OFF_KEY, "on": OFF_KEY}.get(op) \
                or (f"{ops_.TAKE_KEY}.{ref}" if op in ("take", "untake") else ref or op)
            raise AriadneError("graph_not_a_list", t("graph.not_a_list", ref=what))
        error = str(e.__cause__) if e.__cause__ is not None else e.message
        raise AriadneError("graph_cannot_edit", t("graph.cannot_edit", path=path, error=error))
    if status == ops_.ALREADY and noop is not None:
        return already(noop)
    deleted = new is None and old_text is not None
    return {"path": path, "created": created, "deleted": deleted, "old": old, "new": new,
            "diff": _diff(path, old, new, created=old_text is None and new is not None, deleted=deleted),
            "status": CHANGED, "old_sha256": old_sha, "sha256": None if new is None else sha256(new.encode("utf-8"))}


def _diff(path: str, old: str, new: str | None, *, created: bool = False, deleted: bool = False) -> str:
    """The unified diff of one file. A removed file (`new` None) goes to /dev/null; an
    empty file made or removed still has its two header lines."""
    out = "".join(difflib.unified_diff(old.splitlines(keepends=True), (new or "").splitlines(keepends=True),
                                       fromfile=f"a/{path}", tofile="/dev/null" if deleted else f"b/{path}"))
    if not out and (created or deleted):
        out = f"--- {'/dev/null' if created else 'a/' + path}\n+++ {'/dev/null' if deleted else 'b/' + path}\n"
    return out


def _errors(doc) -> set[tuple[str, str]]:
    return {(host, e["message"]) for host, h in doc["hosts"].items() for e in h["errors"]}


def _warnings(doc) -> set[tuple[str, str]]:
    return {(host, w["message"]) for host, h in doc["hosts"].items() for w in h["warnings"]}


def _write(path: Path, data: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".ariadne-tmp")
    if isinstance(data, bytes):
        tmp.write_bytes(data)
    else:
        tmp.write_text(data, encoding="utf-8")
    if path.exists():
        os.chmod(tmp, path.stat().st_mode & 0o7777)
    os.replace(tmp, path)


def _git(repo: Path, *argv) -> None:
    if git_dirs(repo):
        run(["git", "-C", str(repo), *argv], timeout=30)


def _missing_dirs(repo: Path, full: Path) -> list[Path]:
    """The parent directories of `full` (inside the repo) that do not exist yet, outermost first."""
    out, d = [], full.parent
    while d != repo and repo in d.parents and not d.exists():
        out.append(d)
        d = d.parent
    return out[::-1]


def _restore(repo: Path, saved: list) -> list[str]:
    """Put every touched file back byte for byte; new files are unregistered and
    removed, and so are the directories made for them. A file that is no longer what
    Ariadne wrote (someone else wrote it, or removed it, meanwhile) is left as it is:
    returns those paths."""
    foreign = []
    for rel, full, old, dirs, wrote in reversed(saved):
        if sha256(_read(full)) != wrote:
            foreign.append(rel)
            continue
        if old is None:
            _git(repo, "reset", "-q", "--", rel)
            full.unlink(missing_ok=True)
            for d in reversed(dirs):
                try:
                    d.rmdir()
                except OSError:
                    break
        else:
            _write(full, old)
    return sorted(foreign)


def _concurrent(paths_: list[str], cause=None, *, base: str | None = None) -> dict:
    message = (t("graph.differs_from_base", paths=", ".join(paths_), rev=base) if base is not None
               else t("graph.concurrent_edit", paths=", ".join(paths_)))
    return {"code": "graph_concurrent_edit", "message": message, "paths": paths_, "cause": cause}


def _write_files(repo: Path, edits: list) -> tuple[list, dict | None]:
    """Write every edit, each only if the file is still what was planned from (its
    `old_sha256`, when the edit has one). Returns (saved, failure): on a file that
    changed meanwhile, or a write that fails, what was written is undone and `failure`
    is graph_concurrent_edit (or AriadneError graph_cannot_write is raised)."""
    saved = []
    try:
        for edit in edits:
            full = repo / edit["path"]
            old = _read(full)
            if "old_sha256" in edit and sha256(old) != edit["old_sha256"]:
                foreign = _restore(repo, saved)
                return [], _concurrent(sorted({edit["path"], *foreign}))
            if edit["new"] is None:  # rm-set: the file goes (Git's index is left as it is)
                if old is not None:
                    saved.append((edit["path"], full, old, [], None))
                    full.unlink()
                continue
            dirs = _missing_dirs(repo, full) if old is None else []
            data = edit["new"].encode("utf-8")
            saved.append((edit["path"], full, old, dirs, sha256(data)))
            _write(full, data)
            if old is None:
                _git(repo, "add", "--intent-to-add", "--", edit["path"])
    except OSError as e:
        _restore(repo, saved)
        raise AriadneError("graph_cannot_write", t("graph.cannot_write", path=saved[-1][0] if saved else "-", error=str(e)))
    return saved, None


def _apply_files(config, before: dict, edits: list, loader, *, cache: bool = True, seen: dict | None = None) -> dict:
    """Write every edit, evaluate once, and undo all of them if that fails or a machine
    gains an error. The caller holds the repository's lock (`repo_lock`). With `cache`,
    the cache ends equal to the graph of whatever is on disk afterwards."""
    repo = config.repo
    saved, conflict = _write_files(repo, edits)
    if conflict:
        return {**NOTHING, "failure": conflict}
    try:
        after = (loader or load)(config)
        failure = None
    except AriadneError as e:
        after, failure = None, e
    except BaseException:  # Ctrl-C, SIGTERM, SIGHUP before the edit was checked: undo it
        _quiet_cleanup(lambda: _restore(repo, saved))
        raise
    new_errors = sorted(_errors(after) - _errors(before)) if after else []
    if failure or new_errors:
        cause = {"code": failure.code, "message": failure.message} if failure else None
        foreign = _restore(repo, saved)
        if foreign:
            failure_doc = _concurrent(foreign, cause)
            if cache:  # what is on disk now is nobody's graph we know: evaluate it again
                try:
                    evaluate(config, loader)
                except AriadneError:
                    pass
        else:
            failure_doc = cause
            if cache:
                write_cache(before)
        return {"written": False, "reverted": True, "failure": failure_doc,
                "new_errors": [{"host": h, "message": m} for h, m in new_errors],
                "fixed_errors": 0, "new_warnings": []}
    if cache:
        write_cache(after)
    if seen is not None:
        seen["after"] = after  # the graph of the edits, for the scope warning (SPEC §1.4)
    return {"written": True, "reverted": False, "failure": None, "new_errors": [],
            "fixed_errors": len(_errors(before) - _errors(after)),
            "new_warnings": [{"host": h, "message": m} for h, m in sorted(_warnings(after) - _warnings(before))]}


def apply_edit(config, before: dict, edit: dict, loader=None) -> dict:
    """Write the edit, evaluate again, and undo it if it adds errors. A new file is
    registered with `git add --intent-to-add` so the flake sees it."""
    with repo_lock(config.repo):
        return _apply_files(config, before, [edit], loader)


# --- what the caller read (--expect) and a base revision (--base) -------------------

HEX64 = re.compile(r"[0-9a-f]{64}")
ABSENT = "absent"


def _expect_path(raw: str) -> str:
    rel = os.path.normpath(raw)
    if not raw or os.path.isabs(rel) or rel == ".." or rel.startswith("../") or rel == ".":
        raise AriadneError("graph_bad_expect", t("graph.bad_expect", value=raw))
    return rel


def _expect_hash(raw, value: str) -> str | None:
    if raw is None or raw == ABSENT:
        return None
    if isinstance(raw, str) and HEX64.fullmatch(raw.lower()):
        return raw.lower()
    raise AriadneError("graph_bad_expect", t("graph.bad_expect", value=value))


def parse_expect(values) -> dict:
    """`--expect PATH=SHA256` (or PATH=absent), repeatable → {path: hash or None}."""
    out = {}
    for v in values or []:
        path, sep, digest = v.rpartition("=")
        if not sep:
            raise AriadneError("graph_bad_expect", t("graph.bad_expect", value=v))
        add_expect(out, path, _expect_hash(digest, v))
    return out


def add_expect(out: dict, path: str, digest) -> None:
    rel = _expect_path(path)
    if rel in out and out[rel] != digest:
        raise AriadneError("graph_bad_expect", t("graph.expect_twice", path=rel))
    out[rel] = digest


def check_expect(repo: Path, expect: dict | None) -> None:
    """Every expected file is as the caller read it, or graph_stale (nothing is written)."""
    stale = sorted(p for p, want in (expect or {}).items() if sha256(_read(repo / p)) != want)
    if stale:
        raise AriadneError("graph_stale", t("graph.stale", paths=", ".join(stale)), paths=stale)


def _git_out(repo: Path, *argv, timeout: float = 120) -> "object":
    return run(["git", "-c", "core.hooksPath=/dev/null", "-C", str(repo), *argv], timeout=timeout)


def _quiet_cleanup(fn) -> None:
    """Run `fn` with SIGINT, SIGTERM and SIGHUP held back, so a second signal cannot cut
    the cleanup short; they arrive (and raise) once it is done."""
    held = {signal.SIGINT, signal.SIGTERM, signal.SIGHUP}
    try:
        old = signal.pthread_sigmask(signal.SIG_BLOCK, held)
    except (AttributeError, OSError, ValueError):
        old = None
    try:
        fn()
    finally:
        if old is not None:
            signal.pthread_sigmask(signal.SIG_SETMASK, old)


@contextmanager
def base_checkout(repo: Path, rev: str | None):
    """A temporary git worktree at `rev` (detached, hooks off) → (Config of the flake in
    it, {"rev", "commit"}). `rev` None is the working tree as it is: HEAD plus every
    change Git sees (`git diff HEAD`: staged, unstaged and intent-to-add files; files
    Git does not know are not part of the flake either). It is removed on the way out,
    also on an error, Ctrl-C, SIGTERM or SIGHUP (with `signals_raise`). Raises
    graph_base_needs_git | graph_bad_base | graph_base_failed."""
    repo = Path(repo).resolve()
    if not git_dirs(repo):
        raise AriadneError("graph_base_needs_git", t("graph.base_needs_git", path=str(repo)))
    top = _git_out(repo, "rev-parse", "--show-toplevel")
    found = _git_out(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev or 'HEAD'}^{{commit}}")
    if not top.ok or not found.ok or not found.stdout.strip():
        raise AriadneError("graph_bad_base", t("graph.bad_base", rev=rev or "HEAD"))
    commit = found.stdout.strip()
    prefix = repo.relative_to(Path(top.stdout.strip()).resolve())
    tmp = Path(tempfile.mkdtemp(prefix="ariadne-base-"))
    tree = tmp / "checkout"

    def cleanup():
        _git_out(repo, "worktree", "remove", "--force", str(tree), timeout=60)
        shutil.rmtree(tmp, ignore_errors=True)
        _git_out(repo, "worktree", "prune", timeout=60)

    try:
        made = _git_out(repo, "worktree", "add", "--detach", "--quiet", str(tree), commit, timeout=600)
        if not made.ok:
            raise AriadneError("graph_base_failed", t("graph.base_failed", rev=rev or "HEAD", error=_tail(made.stderr) or "-"))
        if rev is None:
            _copy_changes(Path(top.stdout.strip()), tree, tmp / "changes.patch", rev or "HEAD")
        yield Config(repo=tree / prefix), {"rev": rev, "commit": commit}
    finally:
        _quiet_cleanup(cleanup)


def _copy_changes(top: Path, tree: Path, patch: Path, rev: str) -> None:
    """Bring the working tree's changes (against HEAD) into a fresh worktree of HEAD,
    into its index too, so the flake there sees the same files."""
    try:
        out = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-C", str(top), "diff", "--binary",
                              "--no-color", "--no-ext-diff", "HEAD", "--"], capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise AriadneError("graph_base_failed", t("graph.base_failed", rev=rev, error=str(e)))
    if out.returncode != 0:
        raise AriadneError("graph_base_failed", t("graph.base_failed", rev=rev,
                                                  error=_tail(out.stderr.decode(errors="replace")) or "-"))
    if not out.stdout:
        return
    patch.write_bytes(out.stdout)
    applied = _git_out(tree, "apply", "--index", "--whitespace=nowarn", str(patch))
    if not applied.ok:
        raise AriadneError("graph_base_failed", t("graph.base_failed", rev=rev, error=_tail(applied.stderr) or "-"))


def _write_main(config, files: list, result: dict, loader, rev: str) -> dict:
    """After a --base check: write the files into the main checkout, every one only if it
    is byte for byte what it is at the base revision (what the edits were planned and
    checked on), else nothing at all is written (graph_concurrent_edit). Then the cache
    is the main checkout's graph, evaluated again (left as it was if that fails)."""
    repo = config.repo
    differ = sorted(f["path"] for f in files if sha256(_read(repo / f["path"])) != f["old_sha256"])
    if differ:
        return {**NOTHING, "failure": _concurrent(differ, base=rev)}
    _, conflict = _write_files(repo, files)
    if conflict:
        return {**NOTHING, "failure": conflict}
    try:
        evaluate(config, loader)
    except AriadneError:
        pass
    return result


def _old_state(files: list) -> dict:
    """The files' content before the edits (None: did not exist)."""
    return {f["path"]: (None if f["created"] else f["old"]) for f in files}


def run_edits(config, planner, *, yes: bool, expect: dict | None = None, base: str | None = None, loader=None,
              scope=None):
    """Evaluate, plan and (with `yes`) write and check, under the repository's lock.
    `planner(doc, repo)` → (files to write, statuses). Returns (files, statuses, result,
    base info or None). Everything that reads the files happens under the lock (with
    `yes`), so a plan is never made from files that change before it is written.

    `scope(before, after, tree, state)` → the scope warnings (SPEC §1.4), put in
    `result["warnings"]`: `before` the graph the edits were planned on, `after` the graph
    with them when the check already evaluated it (else None), `tree` the `--base`
    checkout (else None: the warning makes its own of the working tree) and `state` the
    files to put back there first (the edits are already written in it). It is not
    called for edits that were undone."""
    def warn(result, before, after=None, tree=None, state=None):
        if scope is not None:
            result["warnings"] = [] if result.get("reverted") else scope(before, after, tree, state)
        return result

    if base is not None:
        with signals_raise(), (repo_lock(config.repo) if yes else nullcontext()):
            check_expect(config.repo, expect)
            with base_checkout(config.repo, base) as (tree, info):
                before = (loader or load)(tree)
                files, statuses = planner(before, tree.repo)
                if not yes or not files:
                    return files, statuses, _no_warnings(dict(NOTHING), scope, files,
                                                         lambda: warn(dict(NOTHING), before, tree=tree)), info
                seen: dict = {}
                result = _apply_files(tree, before, files, loader, cache=False, seen=seen)
                found = warn({}, before, seen.get("after"), tree, _old_state(files)) if result["written"] else {}
            if result["written"]:
                check_expect(config.repo, expect)
                result = _write_main(config, files, result, loader, base)
            if scope is not None:
                result = {**result, "warnings": found.get("warnings", [])}
            return files, statuses, result, info
    if not yes:
        check_expect(config.repo, expect)
        before = evaluate(config, loader)
        files, statuses = planner(before, config.repo)
        return files, statuses, _no_warnings(dict(NOTHING), scope, files, lambda: warn(dict(NOTHING), before)), None
    with signals_raise(), repo_lock(config.repo):
        check_expect(config.repo, expect)
        before = evaluate(config, loader)
        check_expect(config.repo, expect)  # again: evaluating takes a while, and not every writer locks
        files, statuses = planner(before, config.repo)
        if not files:
            return files, statuses, _no_warnings(dict(NOTHING), scope, files, None), None
        seen = {}
        result = _apply_files(config, before, files, loader, seen=seen)
        return files, statuses, warn(result, before, seen.get("after"), None, _old_state(files)), None


def _no_warnings(result: dict, scope, files: list, compute):
    """`result` with its warnings: none when nothing would be written."""
    if scope is None:
        return result
    if not files or compute is None:
        return {**result, "warnings": []}
    return compute()


def _exit(result) -> int:
    return 1 if result["reverted"] or result["failure"] else 0


# --- batches -------------------------------------------------------------------------

NOTHING = {"written": False, "reverted": False, "failure": None, "new_errors": [], "fixed_errors": 0, "new_warnings": []}


class BatchError(AriadneError):
    """An edit of a batch that cannot be planned: `index` is its place in the array,
    `detail` the message the single op would give."""

    def __init__(self, index: int | None, code: str, message: str, detail: str | None = None, **fields):
        super().__init__(code, message, **fields)
        self.index = index
        self.detail = detail if detail is not None else message


def op_value(op: str, args: dict) -> tuple[str | None, object]:
    """(`ref`, `value`) for plan_edit from an op's named arguments: PRIMITIVE.SLOT and
    the value or item; None and the node; SET and ROLE for take/untake; None and the
    description (None: none) for new-set and describe; None, None for rm-set."""
    if op == "set":
        return args["slot"], tomledit.parse_value(args["value"])
    if op in ("add", "remove"):
        return args["slot"], args["item"]
    if op == "unset":
        return args["slot"], None
    if op in ("take", "untake"):
        return args["set"], args["role"]
    if op == "new-set":
        return None, args.get("description") or None
    if op == "describe":
        return None, args["text"]
    if op == "rm-set":
        return None, None
    return None, args["name"]


def parse_batch_doc(text: str) -> tuple[list[tuple[str, str, dict]], dict]:
    """The batch on stdin → (edits, expect): parse_batch_input without `here`."""
    edits, expect, _ = parse_batch_input(text)
    return edits, expect


def parse_batch_input(text: str) -> tuple[list[tuple[str, str, dict]], dict, list]:
    """The batch on stdin → (edits, expect, here of each edit or None). Either an array
    of edits [{"op", "target", "args": [str…], "here"?}], or an object {"edits": [...],
    "expect": {path: sha256 or null}}. Other keys (a `label`, say) are ignored. Raises
    BatchError graph_batch_invalid."""
    from .scope import check_here
    try:
        raw = json.loads(text)
    except ValueError as e:
        raise BatchError(None, "graph_batch_invalid", t("graph.batch_not_json", error=str(e)))
    expect: dict = {}
    if isinstance(raw, dict):
        given = raw.get("expect", {})
        if not isinstance(given, dict):
            raise BatchError(None, "graph_batch_invalid", t("graph.batch_bad_expect"))
        try:
            for path, digest in given.items():
                add_expect(expect, path, _expect_hash(digest, f"{path}={digest}"))
        except AriadneError as e:
            raise BatchError(None, "graph_batch_invalid", e.message)
        raw = raw.get("edits")
    if not isinstance(raw, list):
        raise BatchError(None, "graph_batch_invalid", t("graph.batch_not_list"))
    out, heres = [], []
    for i, item in enumerate(raw):
        def bad(why):
            return BatchError(i, "graph_batch_invalid", t("graph.batch_item", index=i, message=why))
        if not isinstance(item, dict):
            raise bad(t("graph.batch_not_object"))
        op, target, args = item.get("op"), item.get("target"), item.get("args", [])
        if not isinstance(op, str) or op not in OP_ARGS:
            raise bad(t("graph.batch_unknown_op", op=op, ops=", ".join(OP_ARGS)))
        if not isinstance(target, str):
            raise bad(t("graph.batch_no_target"))
        want = OP_ARGS[op]
        lo, hi = ops_.arity(op)
        if not isinstance(args, list) or not lo <= len(args) <= hi or not all(isinstance(a, str) for a in args):
            raise bad(t("graph.batch_args", op=op, n=lo if lo == hi else f"{lo}-{hi}",
                        names=" ".join(w.upper() if j < lo else f"[{w.upper()}]" for j, w in enumerate(want)) or "-"))
        here = item.get("here")
        if here is not None:
            try:
                check_here(here if isinstance(here, str) else repr(here))
            except AriadneError as e:
                raise bad(e.message)
        out.append((op, target, ops_.named_args(op, args)))
        heres.append(here)
    return out, expect, heres


def parse_batch(text: str) -> list[tuple[str, str, dict]]:
    """The edits of the batch on stdin (parse_batch_doc without `expect`)."""
    return parse_batch_doc(text)[0]


class FileState:
    """The files a sequence of planned edits leaves (`spec batch`, `spec replay`): `texts`
    (path → text, None: absent) is what the next edit is planned on; `files()` the files
    that end different from how they started, as `spec batch` writes them. Whether a file
    exists follows `ops.settle`: a file that was there or that `new-set` made stays even
    when it ends empty, one only written into goes when it ends empty, `rm-set` removes it."""

    def __init__(self):
        self.texts: dict = {}
        self.first: dict = {}
        self.sure: dict = {}
        self.order: list = []

    def add(self, op: str, e: dict) -> None:
        """Record a planned edit (`plan_edit`'s dict, or a replay step's) of op `op`."""
        path = e["path"]
        if path not in self.first:
            self.first[path] = (None if e["created"] else e["old"], e["old_sha256"])
            self.sure[path] = not e["created"]
            self.order.append(path)
        self.texts[path], self.sure[path] = ops_.settle(op, e["new"], self.sure[path])

    def files(self) -> list[dict]:
        out = []
        for path in self.order:
            old, old_sha = self.first[path]
            new = self.texts[path]
            if new == old:
                continue  # its edits cancel out: not written
            out.append({"path": path, "created": old is None, "deleted": new is None, "old": old or "", "new": new,
                        "diff": _diff(path, old or "", new, created=old is None, deleted=new is None),
                        "old_sha256": old_sha, "sha256": None if new is None else sha256(new.encode("utf-8"))})
        return out


def plan_batch_status(doc, ops: list, *, repo: Path, idempotent: bool = False) -> tuple[list[dict], list[str]]:
    """plan_batch, and the status of every edit ("changed" or, with `idempotent`,
    "already")."""
    state, statuses = FileState(), []
    for i, (op, target, args) in enumerate(ops):
        try:
            ref, value = op_value(op, args)
            e = plan_edit(doc, op, target, ref, value, repo=repo, texts=state.texts, idempotent=idempotent)
        except AriadneError as err:
            raise BatchError(i, err.code, t("graph.batch_item", index=i, message=f"{op} {target}: {err.message}"),
                             detail=err.message, **err.fields)
        statuses.append(e["status"])
        if e["status"] != ALREADY:
            state.add(op, e)
    return state.files(), statuses


def plan_batch(doc, ops: list, *, repo: Path, idempotent: bool = False) -> list[dict]:
    """Plan every edit in order on the files as the earlier ones left them. Returns one
    entry per file that ends different: {path, created, old, new, diff, old_sha256,
    sha256}, `old` being the file on disk and `diff` covering all its changes. An edit
    that fails (an unknown name, the wrong scope, a noop given the edits before it…)
    fails the whole batch: BatchError with its index, and the code and message the
    single op would give. With `idempotent`, an edit whose postcondition already holds
    is no failure: it changes nothing."""
    return plan_batch_status(doc, ops, repo=repo, idempotent=idempotent)[0]


def _run_batch(config, ops: list, *, yes: bool, loader=None, expect=None, base=None, idempotent=False, scope=None):
    def planner(doc, repo):
        return plan_batch_status(doc, ops, repo=repo, idempotent=idempotent)
    return run_edits(config, planner, yes=yes, expect=expect, base=base, loader=loader, scope=scope)


def scope_hook(config, entries: list[dict], loader=None):
    """The `scope` of run_edits for these edits ({"index", "op", "target", "args",
    "here"}): the graph_wide_effect warnings (SPEC §1.4, ariadne/scope.py)."""
    def hook(before, after, tree, state):
        from . import scope
        return scope.warnings(config, before, entries, tree=tree, state=state, after=after, loader=loader)
    return hook


def _print_scope(result) -> None:
    for w in result.get("warnings", []):
        print(t("graph.warning", message=w["message"]))


def run_batch(config, ops: list, *, yes: bool, loader=None, expect=None, base=None, idempotent=False) -> tuple[list, dict]:
    """Plan a parsed batch and, with `yes`, apply it under the repository's lock and one
    evaluation. Returns (files, result)."""
    files, _, result, _ = _run_batch(config, ops, yes=yes, loader=loader, expect=expect, base=base, idempotent=idempotent)
    return files, result


def _file_doc(f) -> dict:
    return {"file": f["path"], "created": f["created"], "deleted": bool(f.get("deleted")), "diff": f["diff"],
            "old_sha256": f["old_sha256"], "sha256": f["sha256"]}


def _batch_cmd(args) -> int:
    config = load_config(args.flake)
    try:
        expect = parse_expect(args.expect)
        ops, more, heres = parse_batch_input(sys.stdin.read())
        for path, digest in more.items():
            add_expect(expect, path, digest)
        entries = [{"index": i, "op": op, "target": target, "args": ops_.arg_list(op, a), "here": here}
                   for i, ((op, target, a), here) in enumerate(zip(ops, heres))]
        files, statuses, result, base = _run_batch(config, ops, yes=args.yes, expect=expect, base=args.base,
                                                   idempotent=args.idempotent, scope=scope_hook(config, entries))
    except AriadneError as e:
        if args.json:
            emit({"schema": SCHEMA, "op": "batch", "error": {**e.document(), "index": getattr(e, "index", None)}})
        else:
            print(f"ariadne: {e.message}", file=sys.stderr)
        return 2
    if args.json:
        emit({"schema": SCHEMA, "op": "batch", "count": len(ops), "files": [_file_doc(f) for f in files],
              "statuses": statuses, "base": base, **result,
              "ops": canonical_list(ops)})
        return _exit(result)
    paths_ = ", ".join(f["path"] for f in files)
    if base:
        print(t("graph.base_checked", rev=base["rev"], commit=base["commit"][:12]))
    for f in files:
        print(f["diff"].rstrip("\n"))
    _print_scope(result)
    if not files:
        print(t("graph.no_diff"))
    elif not args.yes:
        print(t("graph.dry_run"))
    elif result["reverted"]:
        print(t("graph.batch_reverted", paths=paths_))
        _print_problems(result)
    elif result["failure"]:
        _print_problems(result)
    else:
        print(t("graph.batch_written", paths=paths_))
        _print_written(result)
    return _exit(result)


def _print_problems(result) -> None:
    if result["failure"]:
        print("  " + result["failure"]["message"].replace("\n", "\n  "))
        cause = result["failure"].get("cause")
        if cause:
            print("  " + cause["message"].replace("\n", "\n  "))
    for e in result["new_errors"]:
        print(f"  {e['host']}: " + e["message"].replace("\n", "\n  "))


def _print_written(result) -> None:
    if result["fixed_errors"]:
        print(t("graph.fixed", n=result["fixed_errors"]))
    for w in result["new_warnings"]:
        print(f"  {w['host']}: " + t("graph.warning", message=w["message"]))
    print(t("graph.apply_hint"))


def _edit_cmd(args) -> int:
    config = load_config(args.flake)
    op = args.spec_op
    named = {name: getattr(args, name) for name in OP_ARGS[op]}
    ref, value = op_value(op, named)
    expect = parse_expect(args.expect)
    here = None if args.here is None else _check_here(args.here)
    planned = {}

    def planner(doc, repo):
        e = plan_edit(doc, op, args.target, ref, value, repo=repo, idempotent=args.idempotent)
        planned["edit"] = e
        return ([] if e["status"] == ALREADY else [e]), [e["status"]]

    entries = [{"index": None, "op": op, "target": args.target, "args": ops_.arg_list(op, named), "here": here}]
    _, _, result, base = run_edits(config, planner, yes=args.yes, expect=expect, base=args.base,
                                   scope=scope_hook(config, entries))
    edit = planned["edit"]
    if args.json:
        emit({"schema": SCHEMA, "op": op, "file": edit["path"], "created": edit["created"] and edit["new"] is not None,
              "deleted": bool(edit.get("deleted")), "diff": edit["diff"],
              "status": edit["status"], "old_sha256": edit["old_sha256"], "sha256": edit["sha256"], "base": base,
              **result, "ops": canonical_list([(op, args.target, named)])})
        return _exit(result)
    if base:
        print(t("graph.base_checked", rev=base["rev"], commit=base["commit"][:12]))
    if edit["status"] == ALREADY:
        print(edit["message"] + " " + t("graph.already"))
        return 0
    print(edit["diff"].rstrip("\n") or t("graph.no_diff"))
    _print_scope(result)
    if not args.yes:
        print(t("graph.dry_run"))
    elif result["reverted"]:
        print(t("graph.reverted", path=edit["path"]))
        _print_problems(result)
    elif result["failure"]:
        _print_problems(result)
    else:
        print(t("graph.deleted" if edit.get("deleted") else "graph.written", path=edit["path"]))
        _print_written(result)
    return _exit(result)


def _check_here(raw: str) -> str:
    from .scope import check_here
    return check_here(raw)


def _guard_options(p) -> None:
    p.add_argument("--yes", action="store_true", help=t("graph.opt_yes"))
    p.add_argument("--expect", action="append", metavar="PATH=SHA256", default=[], help=t("graph.opt_expect"))
    p.add_argument("--base", metavar="REV", help=t("graph.opt_base"))
    p.add_argument("--idempotent", action="store_true", help=t("graph.opt_idempotent"))
    p.add_argument("--json", action="store_true")


def register(sub) -> None:
    g = sub.add_parser("graph", help=t("graph.cmd_graph"))
    g.add_argument("host", nargs="?")
    g.add_argument("primitive", nargs="?")
    g.add_argument("--sets", action="store_true", help=t("graph.opt_sets"))
    g.add_argument("--json", action="store_true")
    g.set_defaults(func=_graph_cmd)

    c = sub.add_parser("check", help=t("graph.cmd_check"))
    c.add_argument("--json", action="store_true")
    c.set_defaults(func=_check_cmd)

    u = sub.add_parser("uses", help=t("graph.cmd_uses"))
    u.add_argument("name", metavar="NAME")
    u.add_argument("--json", action="store_true")
    u.set_defaults(func=_uses_cmd)

    d = sub.add_parser("disconnected", help=t("graph.cmd_disconnected"))
    d.add_argument("--json", action="store_true")
    d.set_defaults(func=_disconnected_cmd)

    e = sub.add_parser("explain", help=t("graph.cmd_explain"))
    e.add_argument("host")
    e.add_argument("slot", metavar="PRIMITIVE.SLOT")
    e.add_argument("--user")
    e.add_argument("--json", action="store_true")
    e.set_defaults(func=_explain_cmd)

    s = sub.add_parser("spec", help=t("graph.cmd_spec"))
    ops = s.add_subparsers(dest="spec_op", metavar="<op>", required=True)

    def op(name, *positional):
        p = ops.add_parser(name, help=t(f"graph.op_{name}"))
        p.add_argument("target", metavar="TARGET", help=t("graph.opt_target"))
        for arg, metavar, *optional in positional:
            if optional:
                p.add_argument(arg, metavar=metavar, nargs="?", default=None)
            else:
                p.add_argument(arg, metavar=metavar)
        _guard_options(p)
        p.add_argument("--here", metavar="TARGET", help=t("graph.opt_here"))
        p.set_defaults(func=_edit_cmd)

    op("set", ("slot", "PRIMITIVE.SLOT[.KEY]"), ("value", "VALUE"))
    op("unset", ("slot", "PRIMITIVE.SLOT[.KEY]"))
    op("add", ("slot", "PRIMITIVE.SLOT"), ("item", "ITEM"))
    op("remove", ("slot", "PRIMITIVE.SLOT"), ("item", "ITEM"))
    op("attach", ("name", "NODE"))
    op("detach", ("name", "NODE"))
    op("off", ("name", "NODE"))
    op("on", ("name", "NODE"))
    op("new-set", ("description", "DESCRIPTION", "optional"))
    op("rm-set")
    op("describe", ("text", "TEXT"))
    op("take", ("set", "SET"), ("role", "ROLE"))
    op("untake", ("set", "SET"), ("role", "ROLE"))

    b = ops.add_parser("batch", help=t("graph.op_batch"))
    _guard_options(b)
    b.set_defaults(func=_batch_cmd)

    from . import replay  # `spec replay --onto REV` (SPEC §1.9); it imports this module
    replay.register(ops)
