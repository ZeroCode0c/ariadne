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
DESCRIPTION_KEY, TAKE_KEY = "description", "take"  # a set's description; a host's roles (SPEC §2.7)
WHOLE = "*"  # the key of the ops on a file itself (new-set, rm-set): no slot or frame key is "*"
# The ops of `spec` (SPEC §1.4) and the names of their arguments, in order. The first eight
# came first; the vocabulary grows within the same version (SPEC §1.6), never changes.
OP_ARGS = {"set": ("slot", "value"), "unset": ("slot",), "add": ("slot", "item"), "remove": ("slot", "item"),
           "attach": ("name",), "detach": ("name",), "off": ("name",), "on": ("name",),
           "new-set": ("description",), "rm-set": (), "describe": ("text",),
           "take": ("set", "role"), "untake": ("set", "role")}
OPTIONAL = {"new-set": 1}  # how many trailing arguments an op may leave out
# The ops that take one kind of target only (the others take any).
TARGET_KINDS = {"new-set": "set", "rm-set": "set", "describe": "set", "take": "host", "untake": "host"}
FILE_OPS = ("new-set", "rm-set")  # ops on the file itself: it exists afterwards, or not
# Words no node may be called (the compiler's `reserved`, SPEC §2.2): frame keys and the
# namespace's own options.
RESERVED = ("users", "use", "off", "description", "host", "on", "take", "roles", "from")
NAMING = ("attach", "detach", "off", "on", "take", "untake")  # ops whose first argument names a node or set


def arity(op: str) -> tuple[int, int]:
    """(fewest, most) arguments `op` takes."""
    n = len(OP_ARGS[op])
    return n - OPTIONAL.get(op, 0), n


def arg_list(op: str, named: dict) -> list:
    """The positional arguments of `op` from named ones ({"slot", "value"}…); trailing
    optional ones that are missing (None) are left out."""
    out = [named.get(w) for w in OP_ARGS[op]]
    while len(out) > arity(op)[0] and out and out[-1] is None:
        out.pop()
    return out


def named_args(op: str, args: list) -> dict:
    """The inverse of arg_list: {name: value}, a missing optional argument as None."""
    return {w: (args[i] if i < len(args) else None) for i, w in enumerate(OP_ARGS[op])}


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
ELEMENT_OPS = {"add": "remove", "remove": "add", "attach": "detach", "detach": "attach", "off": "on", "on": "off",
               "take": "untake", "untake": "take"}
ADDING = ("add", "attach", "off", "take")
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
    `[1, 2]`; `{a="x"}` → `{ a = "x" }`. Parsing the result gives the same value again."""
    try:
        return tomledit.format_value(tomledit.parse_value(raw))
    except tomledit.TomlEditError as e:
        raise OpError("ops_invalid", t("ops.bad_value", value=raw, error=str(e)))


def _bad_args(op: str) -> OpError:
    want = OP_ARGS[op]
    lo, hi = arity(op)
    names = " ".join(w.upper() if i < lo else f"[{w.upper()}]" for i, w in enumerate(want)) or "-"
    return OpError("ops_invalid", t("ops.bad_args", op=op, n=lo if lo == hi else f"{lo}-{hi}", names=names))


def canonical(op, target, args) -> dict:
    """The canonical op from `op`, `target` and its arguments (a list of strings as in a
    batch, or the named arguments `spec` parses: {"slot", "value"|"item"}, {"name"},
    {"description"}, {"text"} or {"set", "role"})."""
    if not isinstance(op, str) or op not in OP_ARGS:
        raise OpError("ops_invalid", t("ops.bad_op", op=op, ops=", ".join(OP_ARGS)))
    want = OP_ARGS[op]
    lo, hi = arity(op)
    if isinstance(args, dict):
        args = arg_list(op, args)
    if not isinstance(args, list) or not lo <= len(args) <= hi or not all(isinstance(a, str) for a in args):
        raise _bad_args(op)
    args = list(args)
    if want and want[0] == "slot":
        # PRIMITIVE.SLOT, or for set/unset PRIMITIVE.SLOT.KEY: one key of a map slot
        parts = args[0].split(".")
        if len(parts) not in ((2, 3) if op in ("set", "unset") else (2,)) \
                or not all(tomledit.BARE_KEY.match(x) for x in parts):
            raise OpError("ops_invalid", t("ops.bad_slot", ref=args[0]))
    elif op in NAMING and not all(args):
        raise _bad_args(op)  # a node, a set or a role is never empty
    if op == "set":
        args[1] = canonical_value(args[1])
    if op == "new-set" and args == [""]:
        args = []  # an empty description is none: one spelling
    canon = canonical_target(target)
    if op in TARGET_KINDS and not canon.startswith(TARGET_KINDS[op] + ":"):
        raise OpError("ops_invalid", t("ops.bad_op_target", op=op, kind=TARGET_KINDS[op]))
    return {"v": VERSION, "op": op, "target": canon, "args": args}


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
    """What an op touches: (file, PRIMITIVE.SLOT) for set/unset/add/remove (or
    PRIMITIVE.SLOT.KEY for one key of a map), (file, "use")
    for attach/detach, (file, "off") for off/on, (file, "description") for describe,
    (file, "take.SET") for take/untake and (file, "*"), the file itself, for new-set and
    rm-set."""
    name = op["op"]
    if name in ("attach", "detach"):
        k = USE_KEY
    elif name in ("off", "on"):
        k = OFF_KEY
    elif name in FILE_OPS:
        k = WHOLE
    elif name == "describe":
        k = DESCRIPTION_KEY
    elif name in ("take", "untake"):
        k = f"{TAKE_KEY}.{op['args'][0]}"
    else:
        k = op["args"][0]
    return target_file(op["target"]), k


def set_of(op: dict) -> str | None:
    """The set an op's target is (`set:S` → S), or None."""
    return op["target"][len("set:"):] if op["target"].startswith("set:") else None


def named_set(op: dict) -> str | None:
    """The set an op names from its arguments, if what it names is a set: the node of an
    attach/detach/off/on up to its first `/` (a role's part `S/ROLE` names S; a
    primitive's own node names the primitive, which is never a set), or the SET of
    take/untake. None for the other ops."""
    if op["op"] in ("take", "untake"):
        return op["args"][0]
    if op["op"] in ("attach", "detach", "off", "on"):
        return op["args"][0].split("/", 1)[0]
    return None


# --- applying ops to texts -----------------------------------------------------------

def _literal(v) -> str | None:
    try:
        return tomledit.format_value(v)
    except tomledit.TomlEditError:
        return None


def _edit(path: str, old: str, table, k, value, remove: bool) -> str:
    try:
        return tomledit.edit(old, table, k, value, remove=remove)
    except tomledit.TomlEditError as e:
        raise OpError("ops_cannot_edit", t("ops.cannot_edit", path=path, error=str(e))) from e


def roles_of(value) -> list[str] | None:
    """A `[take]` entry as a list of roles (a string is one role); None when it is
    neither a string nor a list of strings."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(x, str) for x in value):
        return list(value)
    return None


def take_value(roles: list[str]):
    """The one shape `take` writes: one role a string, several a list, none nothing (None)."""
    return None if not roles else roles[0] if len(roles) == 1 else list(roles)


def _apply_set_op(text: str | None, op: dict, path: str) -> tuple[str | None, str]:
    """new-set and rm-set: the file itself."""
    name, args = op["op"], op["args"]
    if name == "rm-set":
        return None, (ALREADY if text is None else APPLIED)
    if text is None:
        return ("" if not args else _edit(path, "", None, DESCRIPTION_KEY, args[0], False)), APPLIED
    if not args:
        return text, ALREADY
    try:
        have = tomllib.loads(text).get(DESCRIPTION_KEY)
    except tomllib.TOMLDecodeError as e:
        raise OpError("ops_bad_file", t("ops.bad_file", path=path, error=str(e)))
    if have == args[0]:
        return text, ALREADY
    raise OpError("ops_set_exists", t("ops.set_exists", path=path, description=json.dumps(have, ensure_ascii=False)))


def apply(text: str | None, op: dict) -> tuple[str | None, str]:
    """Apply one canonical op to its file's text (None: the file does not exist yet).
    Returns (new text, status): "applied", or "already" when the file has the op's effect
    already (where `spec` says graph_noop; for `set` and `describe`, the same value: the
    line is still rewritten, as `spec` does). The new text is None only after `rm-set`
    (the file goes). Only file checks: names, scopes and the Nix spec need the graph.
    Raises OpError ops_bad_file | ops_not_a_list | ops_cannot_edit | ops_set_exists."""
    path = target_file(op["target"])
    name, args = op["op"], op["args"]
    if name in FILE_OPS:
        return _apply_set_op(text, op, path)
    old = "" if text is None else text
    try:
        data = tomllib.loads(old)
    except tomllib.TOMLDecodeError as e:
        raise OpError("ops_bad_file", t("ops.bad_file", path=path, error=str(e)))
    if name == "describe":
        have = data.get(DESCRIPTION_KEY)
        if not args[0]:
            if have is None:
                return old, ALREADY
            return _edit(path, old, None, DESCRIPTION_KEY, None, True), APPLIED
        return _edit(path, old, None, DESCRIPTION_KEY, args[0], False), (ALREADY if have == args[0] else APPLIED)
    if name in ("take", "untake"):
        set_, role = args
        table = data.get(TAKE_KEY, {})
        if not isinstance(table, dict):
            raise OpError("ops_cannot_edit", t("ops.cannot_edit", path=path, error=t("ops.take_not_table")))
        roles = roles_of(table.get(set_))
        if roles is None:
            raise OpError("ops_not_a_list", t("ops.not_a_list", ref=f"{TAKE_KEY}.{set_}", path=path))
        if (role in roles) == (name == "take"):
            return old, ALREADY
        value = take_value(roles + [role] if name == "take" else [r for r in roles if r != role])
        return _edit(path, old, TAKE_KEY, set_, value, value is None), APPLIED
    if name in ("set", "unset") and args[0].count(".") == 2:
        return _apply_map_key(old, data, op, path)
    if name in ("set", "unset") and args[0] in tomledit.tables(old):
        # the slot is written as a [P.S] subtable (a map): a whole value replaces it
        prim, _, slot = args[0].partition(".")
        mine = data.get(prim, {}).get(slot) if isinstance(data.get(prim), dict) else None
        if name == "set" and _literal(mine) == args[1]:
            return old, ALREADY  # the same map: left in its form
        try:
            rest = tomledit.drop_table(old, args[0])
        except tomledit.TomlEditError as e:
            raise OpError("ops_cannot_edit", t("ops.cannot_edit", path=path, error=str(e))) from e
        if name == "unset":
            return rest, APPLIED
        return _edit(path, rest, prim, slot, tomllib.loads(f"v = {args[1]}")["v"], False), APPLIED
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
    return _edit(path, old, table, k, value, remove), status


def _apply_map_key(old: str, data: dict, op: dict, path: str) -> tuple[str, str]:
    """set/unset of PRIMITIVE.SLOT.KEY: one key of a map slot, in the form the file
    writes it. An inline table (`slot = { … }` in `[P]`) is rewritten on its line; a
    `[P.S]` subtable, or no value yet, gets the key as a line of its own (a new subtable
    goes right after `[P]`). Removing the last key removes the slot from the file (an
    empty table is no table, SPEC §1.5)."""
    name, args = op["op"], op["args"]
    prim, slot, k = args[0].split(".")
    table = data.get(prim)
    cur = table.get(slot) if isinstance(table, dict) else None
    if cur is not None and not isinstance(cur, dict):
        raise OpError("ops_not_a_table", t("ops.not_a_table", ref=f"{prim}.{slot}", path=path))
    cur = dict(cur or {})
    if name == "unset":
        if k not in cur:
            return old, ALREADY
        value, status = None, APPLIED
    else:
        value = tomllib.loads(f"v = {args[1]}")["v"]
        status = ALREADY if k in cur and _literal(cur[k]) == args[1] else APPLIED
    if tomledit.has_key(old, prim, slot):  # an inline table in [P]
        if name == "unset":
            cur.pop(k)
        else:
            cur[k] = value
        return _edit(path, old, prim, slot, cur or None, not cur), status
    return _edit(path, old, f"{prim}.{slot}", k, value, name == "unset"), status


def settle(op_name: str, new: str | None, sure: bool) -> tuple[str | None, bool]:
    """Where a file stands after an op along a sequence: (its text, None when absent;
    whether it exists whatever its content). A file that existed, or that `new-set` made,
    is `sure`: it stays even if it ends empty. One an op made by writing into it (an
    `attach` on an absent set file, say) exists only while it has content, so edits
    that cancel out leave no file (SPEC §1.4, batches). `rm-set` removes it."""
    if op_name == "rm-set":
        return None, False
    if op_name == "new-set":
        return new, True
    if new == "" and not sure:
        return None, False
    return new, sure


class ReplayError(OpError):
    def __init__(self, index: int, err: OpError):
        super().__init__(err.code, err.message)
        self.index = index


def apply_all(texts: dict, ops: list[dict]) -> tuple[dict, list[str]]:
    """Apply ops in order to a map path → text (None: absent). Returns the new map (a
    file still empty that did not exist stays absent, as `spec batch` writes no file
    whose edits cancel out, unless `new-set` made it: `settle`) and each op's status.
    Raises ReplayError with the index."""
    out, statuses = dict(texts), []
    sure = {p: v is not None for p, v in texts.items()}
    for i, op in enumerate(ops):
        path = target_file(op["target"])
        try:
            new, status = apply(out.get(path), op)
        except OpError as e:
            raise ReplayError(i, e)
        out[path], sure[path] = settle(op["op"], new, sure.get(path, False))
        statuses.append(status)
    return out, statuses  # every path given or touched; None: absent


# --- commutation ---------------------------------------------------------------------

def _commutes_file(a: dict, b: dict) -> str:
    """commutes() when one of the two is new-set or rm-set (SPEC §1.6, the rows below the
    line): an op on the file itself clashes with any other op on that file; rm-set S
    also clashes with an op elsewhere that names S (one of the two is refused in one
    order); new-set S does not (the other op only needs it: `needs`)."""
    if a["op"] in FILE_OPS and b["op"] in FILE_OPS:
        if set_of(a) != set_of(b):
            return "independent"
        return "same" if a["op"] == b["op"] and a["args"] == b["args"] else "clash"
    x, y = (a, b) if a["op"] in FILE_OPS else (b, a)
    if target_file(y["target"]) == target_file(x["target"]):
        return "clash"
    if x["op"] == "rm-set" and named_set(y) == set_of(x):
        return "clash"
    return "independent"


def needs(a: dict, b: dict) -> bool:
    """Does `a` need what `b` makes? True when `b` is `new-set S` and `a` (not itself an op
    on the file) names S or edits `sets/S.toml`: applied without it, `spec` would refuse
    `a` (an unknown node, set or role). For the files the two may be independent."""
    if b["op"] != "new-set" or a["op"] in FILE_OPS:
        return False
    return named_set(a) == set_of(b) or target_file(a["target"]) == target_file(b["target"])


def commutes(a: dict, b: dict) -> str:
    """"independent" | "same" | "clash" for two canonical ops (SPEC §1.6, table).
    independent: either order, both take effect and the files end with the same data.
    same: they have the same effect; after one, the other is `already`.
    clash: the order decides the result, or one undoes the other."""
    if a["op"] in FILE_OPS or b["op"] in FILE_OPS:
        return _commutes_file(a, b)
    ka, kb = key(a), key(b)
    if ka != kb:
        if ka[0] == kb[0] and (ka[1].startswith(kb[1] + ".") or kb[1].startswith(ka[1] + ".")):
            return "clash"  # a whole map against one of its keys: conservative, like a list and an item
        return "independent"
    oa, ob = a["op"], b["op"]
    if oa in ELEMENT_OPS and ob in ELEMENT_OPS:
        if a["args"][-1] != b["args"][-1]:
            return "independent"
        return "same" if oa == ob else "clash"
    if oa in ELEMENT_OPS or ob in ELEMENT_OPS:
        return "clash"  # a whole value against one of its items: conservative
    if oa == ob == "unset" or (oa == ob == "set" and a["args"][1] == b["args"][1]) \
            or (oa == ob == "describe" and a["args"] == b["args"]):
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
              "ops": [a, b], "keys": [list(key(a)), list(key(b))], "needs": [needs(a, b), needs(b, a)]})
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
