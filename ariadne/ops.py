"""Operations (docs/SPEC.md §1.6): the canonical form of a `spec` edit, the commit
trailers that carry it, replaying ops on file texts, commutation, and `ariadne ops`.

An op is `{"v": 1, "op", "target", "args": [str…]}`, the same shape `spec batch` reads,
with the target and the arguments in one canonical spelling. Everything here is pure
(no Nix, no graph): an op is applied to the text of its file with the code path the CLI
uses (tomledit), so a commit made by `ariadne spec` can be checked by replaying its ops
on its parent's files. The git side (`ariadne ops REV`) only reads.

Built on top (CONTRACT.md §4, ariadne/replay.py): `spec replay --onto REV`, which
applies local ops over REV's files and classifies each one with its status and `commutes`.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

from . import tomledit
from .core import SCHEMA, AriadneError, emit, load_config, t

USE_KEY, OFF_KEY = "use", "off"  # frame keys: what a file uses, and what it cuts (SPEC §2.2)
# The eight ops of `spec` (SPEC §1.4) and the names of their arguments, in order.
OP_ARGS = {"set": ("slot", "value"), "unset": ("slot",), "add": ("slot", "item"), "remove": ("slot", "item"),
           "attach": ("name",), "detach": ("name",), "off": ("name",), "on": ("name",)}


def parse_target(raw: str) -> tuple[str, dict]:
    """host:H | user:U | user:U@H | set:S  →  (kind, {host, user, set})."""
    kind, sep, rest = raw.partition(":")
    if not sep or not rest:
        raise AriadneError("graph_bad_target", t("graph.bad_target", target=raw))
    if kind == "user" and "@" in rest:
        user, _, host = rest.partition("@")
        if not user or not host:
            raise AriadneError("graph_bad_target", t("graph.bad_target", target=raw))
        return "user@host", {"user": user, "host": host}
    if kind in ("host", "user", "set"):
        return kind, {kind: rest}
    raise AriadneError("graph_bad_target", t("graph.bad_target", target=raw))


VERSION = 1  # the op format; every op carries it as "v"
TRAILER = "Ariadne-Op"
# Where each kind of spec file lives: the compiler's `files` (SPEC §2.2), fixed there, so
# ops resolve to files without evaluating the flake.
FILES = {"host": "hosts/{host}/host.toml", "user": "users/{user}/user.toml",
         "user@host": "users/{user}/on/{host}.toml", "set": "sets/{set}.toml"}
SPEC_FILE = re.compile(r"^(hosts/[^/]+/host|users/[^/]+/user|users/[^/]+/on/[^/]+|sets/[^/]+)\.toml$")
ELEMENT_OPS = {"add": "remove", "remove": "add", "attach": "detach", "detach": "attach", "off": "on", "on": "off"}
ADDING = ("add", "attach", "off")
ABSENT = None  # a file that does not exist, in a texts map
APPLIED, ALREADY = "applied", "already"  # what `apply` says it did


class OpError(AriadneError):
    """An op that is not well formed (ops_invalid, ops_version) or cannot be applied to a
    file (ops_bad_file, ops_not_a_list, ops_cannot_edit)."""


# --- the canonical form --------------------------------------------------------------

def canonical_target(raw) -> str:
    """The target in the grammar `spec` reads (and nothing stricter, so that every edit
    `spec` makes has its op). Whether its file is a safe path is target_file's check."""
    if not isinstance(raw, str):
        raise OpError("ops_invalid", t("ops.bad_target", target=raw))
    try:
        kind, names = parse_target(raw)
    except AriadneError:
        raise OpError("ops_invalid", t("ops.bad_target", target=raw))
    if kind == "user@host":
        return f"user:{names['user']}@{names['host']}"
    return f"{kind}:{names[kind]}"


def canonical_value(raw: str) -> str:
    """A `set` VALUE as the CLI reads it (a TOML literal, else a plain string), written
    back as the one TOML literal tomledit writes for it: `x`, `"x"` → `"x"`; `[ 1,2 ]` →
    `[1, 2]`. Parsing the result gives the same value again."""
    try:
        return tomledit.format_value(tomledit.parse_value(raw))
    except tomledit.TomlEditError as e:
        raise OpError("ops_invalid", t("ops.bad_value", value=raw, error=str(e)))


def canonical(op, target, args) -> dict:
    """The canonical op from `op`, `target` and its arguments (a list of strings as in a
    batch, or the named arguments `spec` parses: {"slot", "value"|"item"} or {"name"})."""
    if op not in OP_ARGS:
        raise OpError("ops_invalid", t("ops.bad_op", op=op, ops=", ".join(OP_ARGS)))
    want = OP_ARGS[op]
    if isinstance(args, dict):
        args = [args.get(w) for w in want]
    if not isinstance(args, list) or len(args) != len(want) or not all(isinstance(a, str) for a in args):
        raise OpError("ops_invalid", t("ops.bad_args", op=op, n=len(want), names=" ".join(w.upper() for w in want)))
    args = list(args)
    if want[0] == "slot":
        prim, dot, slot = args[0].partition(".")
        if not dot or not tomledit.BARE_KEY.match(prim) or not tomledit.BARE_KEY.match(slot):
            raise OpError("ops_invalid", t("ops.bad_slot", ref=args[0]))
    elif not args[0]:
        raise OpError("ops_invalid", t("ops.bad_args", op=op, n=len(want), names=" ".join(w.upper() for w in want)))
    if op == "set":
        args[1] = canonical_value(args[1])
    return {"v": VERSION, "op": op, "target": canonical_target(target), "args": args}


def canonical_list(edits) -> list[dict]:
    """[(op, target, args)] as graph.parse_batch returns them → canonical ops."""
    return [canonical(op, target, args) for op, target, args in edits]


def from_json(obj, *, need_version: bool = True) -> dict:
    """An op read back (a trailer, stdin): checked and made canonical. `v` must be
    VERSION (ops_version); without `need_version` a missing `v` means VERSION."""
    if not isinstance(obj, dict):
        raise OpError("ops_invalid", t("ops.not_an_op"))
    v = obj.get("v", None if need_version else VERSION)
    if v != VERSION or isinstance(v, bool):
        raise OpError("ops_version", t("ops.bad_version", v=json.dumps(v), version=VERSION))
    op = canonical(obj.get("op"), obj.get("target"), obj.get("args"))
    target_file(op["target"])
    return op


def dumps(op: dict) -> str:
    """Compact JSON, keys in the order v, op, target, args: one line, always the same bytes."""
    return json.dumps({k: op[k] for k in ("v", "op", "target", "args")}, ensure_ascii=False, separators=(",", ":"))


def trailer(op: dict) -> str:
    return f"{TRAILER}: {dumps(op)}"


def target_file(target: str) -> str:
    """The target's spec file, relative to the flake. A name with a `.` or `..` path
    segment or a backslash is refused (ops_invalid): an op read from Git never names a
    file outside the spec directories."""
    kind, names = parse_target(target)
    if any(seg in (".", "..") or "\\" in n for n in names.values() for seg in n.split("/")):
        raise OpError("ops_invalid", t("ops.bad_target", target=target))
    return (FILES[kind].replace("{host}", names.get("host", "")).replace("{user}", names.get("user", ""))
            .replace("{set}", names.get("set", "")))


_TARGET_OF = (("host", re.compile(r"^hosts/([^/]+)/host\.toml$")), ("user@host", re.compile(r"^users/([^/]+)/on/([^/]+)\.toml$")),
              ("user", re.compile(r"^users/([^/]+)/user\.toml$")), ("set", re.compile(r"^sets/([^/]+)\.toml$")))


def target_of(path: str) -> str | None:
    """The target whose file is `path` (relative to the flake), the inverse of
    target_file: `hosts/H/host.toml` → `host:H`, … None when `path` is not a spec file
    or no target names it (a name `target_file` refuses, a user name with `@`)."""
    for kind, rx in _TARGET_OF:
        m = rx.match(path)
        if not m:
            continue
        raw = f"user:{m[1]}@{m[2]}" if kind == "user@host" else f"{kind}:{m[1]}"
        try:
            if target_file(canonical_target(raw)) == path:
                return canonical_target(raw)
        except AriadneError:
            pass
        return None
    return None


def key(op: dict) -> tuple[str, str]:
    """What an op touches: (file, PRIMITIVE.SLOT) for set/unset/add/remove, (file, "use")
    for attach/detach, (file, "off") for off/on."""
    if op["op"] in ("attach", "detach"):
        k = USE_KEY
    elif op["op"] in ("off", "on"):
        k = OFF_KEY
    else:
        k = op["args"][0]
    return target_file(op["target"]), k


# --- applying ops to texts -----------------------------------------------------------

def _literal(v) -> str | None:
    try:
        return tomledit.format_value(v)
    except tomledit.TomlEditError:
        return None


def apply(text: str | None, op: dict) -> tuple[str, str]:
    """Apply one canonical op to its file's text (None: the file does not exist yet).
    Returns (new text, status): "applied", or "already" when the file has the op's effect
    already (where `spec` says graph_noop; for `set`, the same value: the line is still
    rewritten, as `spec` does). Only file checks: names, scopes and the Nix spec need the
    graph. Raises OpError ops_bad_file | ops_not_a_list | ops_cannot_edit."""
    path = target_file(op["target"])
    old = "" if text is None else text
    try:
        data = tomllib.loads(old)
    except tomllib.TOMLDecodeError as e:
        raise OpError("ops_bad_file", t("ops.bad_file", path=path, error=str(e)))
    name, args = op["op"], op["args"]
    if name in ("attach", "detach", "off", "on"):
        node = args[0]
        k = USE_KEY if name in ("attach", "detach") else OFF_KEY
        listed = data.get(k, [])
        if not isinstance(listed, list):
            raise OpError("ops_not_a_list", t("ops.not_a_list", ref=k, path=path))
        if (node in listed) == (name in ADDING):
            return old, "already"
        rest = listed + [node] if name in ADDING else [x for x in listed if x != node]
        table, value, remove, status = None, rest, not rest and name not in ADDING, "applied"
    else:
        prim, _, slot = args[0].partition(".")
        table, k = prim, slot
        mine = data[prim].get(slot) if isinstance(data.get(prim), dict) else None
        if name == "set":
            value, remove = tomllib.loads(f"v = {args[1]}")["v"], False
            status = "already" if mine is not None and _literal(mine) == args[1] else "applied"
        elif name == "unset":
            if mine is None:
                return old, "already"
            value, remove, status = None, True, "applied"
        else:
            if mine is not None and not isinstance(mine, list):
                raise OpError("ops_not_a_list", t("ops.not_a_list", ref=args[0], path=path))
            mine = list(mine or [])
            if (args[1] in mine) == (name == "add"):
                return old, "already"
            value = mine + [args[1]] if name == "add" else [x for x in mine if x != args[1]]
            remove, status = False, "applied"
    try:
        new = tomledit.edit(old, table, k, value, remove=remove)
    except tomledit.TomlEditError as e:
        raise OpError("ops_cannot_edit", t("ops.cannot_edit", path=path, error=str(e))) from e
    return new, status


class ReplayError(OpError):
    def __init__(self, index: int, err: OpError):
        super().__init__(err.code, err.message)
        self.index = index


def apply_all(texts: dict, ops: list[dict]) -> tuple[dict, list[str]]:
    """Apply ops in order to a map path → text (None: absent). Returns the new map (a
    file still empty that did not exist stays absent, as `spec batch` writes no file
    whose edits cancel out) and each op's status. Raises ReplayError with the index."""
    out, statuses = dict(texts), []
    for i, op in enumerate(ops):
        path = target_file(op["target"])
        try:
            new, status = apply(out.get(path), op)
        except OpError as e:
            raise ReplayError(i, e)
        out[path] = new
        statuses.append(status)
    return {p: (None if v == "" and texts.get(p) is None else v) for p, v in out.items()
            if v is not None or p in texts}, statuses


# --- commutation ---------------------------------------------------------------------

def commutes(a: dict, b: dict) -> str:
    """"independent" | "same" | "clash" for two canonical ops (SPEC §1.6, table).
    independent: either order, both take effect and the files end with the same data.
    same: they have the same effect; after one, the other is `already`.
    clash: the order decides the result, or one undoes the other."""
    ka, kb = key(a), key(b)
    if ka != kb:
        return "independent"
    oa, ob = a["op"], b["op"]
    if oa in ELEMENT_OPS and ob in ELEMENT_OPS:
        if a["args"][-1] != b["args"][-1]:
            return "independent"
        return "same" if oa == ob else "clash"
    if oa in ELEMENT_OPS or ob in ELEMENT_OPS:
        return "clash"  # a whole value against one of its items: conservative
    if oa == ob == "unset" or (oa == ob == "set" and a["args"][1] == b["args"][1]):
        return "same"
    return "clash"


# --- git (read only) -----------------------------------------------------------------

def _git(repo: Path, *argv, input: bytes | None = None) -> bytes:
    try:
        cp = subprocess.run(["git", "-C", str(repo), *argv], input=input, capture_output=True, timeout=60)
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        raise AriadneError("ops_git_failed", t("ops.git_failed", command=argv[0], error=str(e)))
    if cp.returncode != 0:
        raise AriadneError("ops_git_failed", t("ops.git_failed", command=argv[0],
                                               error=cp.stderr.decode(errors="replace").strip()[-800:]))
    return cp.stdout


def _prefix(repo: Path) -> str:
    try:
        return _git(repo, "rev-parse", "--show-prefix").decode().strip()
    except AriadneError:
        raise AriadneError("ops_not_a_repo", t("ops.not_a_repo", path=str(repo)))


def _commits(repo: Path, rev: str) -> list[str]:
    try:
        if ".." in rev:
            out = _git(repo, "rev-list", "--reverse", "--topo-order", rev, "--")
            return out.decode().split()
        return [_git(repo, "rev-parse", "--verify", "--end-of-options", f"{rev}^{{commit}}").decode().strip()]
    except AriadneError as e:
        raise AriadneError("ops_bad_revision", t("ops.bad_revision", rev=rev, error=e.message))


def _blobs(repo: Path, prefix: str, rev: str | None, paths: list[str]) -> dict:
    """path → bytes at `rev` (None: absent, or no rev)."""
    if rev is None or not paths:
        return {p: None for p in paths}
    query = "".join(f"{rev}:{prefix}{p}\n" for p in paths).encode()
    out, at, res = _git(repo, "cat-file", "--batch", input=query), 0, {}
    for p in paths:
        nl = out.index(b"\n", at)
        head = out[at:nl].split()
        at = nl + 1
        if len(head) == 3 and head[1] == b"blob":
            size = int(head[2])
            res[p] = out[at:at + size]
            at += size + 1
        else:
            res[p] = None
    return res


def _changed(repo: Path, parent: str | None, sha: str) -> list[str]:
    argv = ["diff-tree", "-r", "--name-only", "--no-renames", "--relative", "-z"]
    argv += [parent, sha] if parent else ["--root", "--no-commit-id", sha]
    names = [n for n in _git(repo, *argv).decode("utf-8", "replace").split("\0") if n]
    return sorted(n for n in names if SPEC_FILE.match(n))


def _trailers(repo: Path, sha: str) -> list[str]:
    out = _git(repo, "show", "-s", f"--format=%(trailers:key={TRAILER},valueonly,unfold)", sha)
    return [line for line in out.decode("utf-8", "replace").splitlines() if line.strip()]


def _decode(blobs: dict) -> dict:
    return {p: (None if b is None else b.decode("utf-8")) for p, b in blobs.items()}


def commit_entry(repo: Path, prefix: str, sha: str) -> dict | None:
    """One commit's ops and whether its spec changes are manual (SPEC §1.6); None when it
    has neither spec changes nor trailers."""
    meta = _git(repo, "show", "-s", "--format=%P%x00%s", sha).decode("utf-8", "replace")
    parents_, _, subject = meta.rstrip("\n").partition("\0")
    parents = parents_.split()
    parent = parents[0] if parents else None
    files = _changed(repo, parent, sha)
    ops, invalid = [], []
    for raw in _trailers(repo, sha):
        try:
            ops.append(from_json(json.loads(raw)))
        except ValueError:
            invalid.append({"trailer": raw, "code": "ops_invalid"})
        except OpError as e:
            invalid.append({"trailer": raw, "code": e.code})
    if not files and not ops and not invalid:
        return None
    entry = {"commit": sha, "parents": parents, "subject": subject, "merge": len(parents) > 1,
             "files": files, "ops": ops, "invalid": invalid, "manual": None, "differs": [], "replay_error": None}
    if entry["merge"]:
        return entry  # not judged: a merge's changes are its parents'
    touched = sorted(set(files) | {target_file(op["target"]) for op in ops})
    before, after = _blobs(repo, prefix, parent, touched), _blobs(repo, prefix, sha, touched)
    try:
        replayed, _ = apply_all(_decode(before), ops)
    except UnicodeDecodeError as e:
        entry["replay_error"] = {"code": "ops_bad_file", "message": str(e), "index": None}
    except ReplayError as e:
        entry["replay_error"] = {"code": e.code, "message": e.message, "index": e.index}
    else:
        entry["differs"] = [p for p in touched
                            if (None if replayed.get(p) is None else replayed[p].encode("utf-8")) != after[p]]
    entry["manual"] = bool(invalid or entry["replay_error"] or entry["differs"])
    return entry


def log(repo: Path, rev: str) -> dict:
    prefix = _prefix(repo)
    commits, skipped = [], 0
    for sha in _commits(repo, rev):
        e = commit_entry(repo, prefix, sha)
        if e is None:
            skipped += 1
        else:
            commits.append(e)
    return {"schema": SCHEMA, "op": "ops", "version": VERSION, "rev": rev, "commits": commits, "skipped": skipped}


# --- command line --------------------------------------------------------------------

def _op_line(op: dict) -> str:
    return " ".join([op["op"], op["target"], *op["args"]])


def _commutes_cmd(args) -> int:
    try:
        raw = json.loads(sys.stdin.read())
    except ValueError as e:
        raise OpError("ops_invalid", t("ops.stdin_not_json", error=str(e)))
    if not isinstance(raw, list) or len(raw) != 2:
        raise OpError("ops_invalid", t("ops.stdin_two_ops"))
    a, b = (from_json(x, need_version=False) for x in raw)
    result = commutes(a, b)
    if args.json:
        emit({"schema": SCHEMA, "op": "commutes", "version": VERSION, "result": result,
              "ops": [a, b], "keys": [list(key(a)), list(key(b))]})
    else:
        print(result)
    return 0


def _ops_cmd(args) -> int:
    if args.rev == "infer":
        from . import infer  # infer imports ops
        return infer.cmd(args)
    if args.paths or args.base or args.staged:
        raise AriadneError("ops_invalid_arguments", t("ops.infer_only"))
    if args.rev == "commutes":
        return _commutes_cmd(args)
    doc = log(load_config(args.flake).repo, args.rev)
    if args.json:
        emit(doc)
        return 0
    for c in doc["commits"]:
        flag = t("ops.merge") if c["merge"] else (t("ops.manual") if c["manual"] else t("ops.replayed"))
        print(f"{c['commit'][:12]} {c['subject']}  [{flag}]")
        for op in c["ops"]:
            print(f"  {_op_line(op)}")
        for bad in c["invalid"]:
            print("  " + t("ops.invalid_trailer", trailer=bad["trailer"], code=bad["code"]))
        if c["replay_error"]:
            print("  " + c["replay_error"]["message"])
        for p in c["differs"]:
            print("  " + t("ops.differs", path=p))
    if not doc["commits"]:
        print(t("ops.none"))
    return 0


def register(sub) -> None:
    p = sub.add_parser("ops", help=t("ops.cmd_ops"))
    p.add_argument("rev", metavar="REV|REV1..REV2|commutes|infer", help=t("ops.opt_rev"))
    p.add_argument("paths", nargs="*", metavar="PATH", help=t("ops.opt_paths"))
    p.add_argument("--base", metavar="REV", help=t("ops.opt_base"))
    p.add_argument("--staged", action="store_true", help=t("ops.opt_staged"))
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_ops_cmd)
