"""`ariadne spec replay --onto REV` (docs/SPEC.md §1.9): local ops replayed over REV.

A front end that moves spec changes between machines through Git (nixctl) rebases a
machine's own edits onto what arrived. Rebasing the text can conflict where the data
does not, so it rebases the ops instead: the local ops (from `ariadne ops BASE..HEAD`)
and the upstream ones (`ariadne ops BASE..REV`) go to stdin, and each local op is
applied, in order and idempotently, to REV's files in a temporary worktree (the
machinery of `--base`). Each one ends `applied`, `already`, `clash` (it does not commute
with an upstream op, or with an earlier local op that was not applied: it is `pending`,
for a person to decide) or `precondition` (REV no longer has what it needs). The result
is evaluated once; with `--yes` it is written into the main checkout under `--base`'s
rule. Ariadne never commits: the `ops` of the result are what the caller's commit
records.

The classification (`classify`) is pure: it takes a `step` that applies one op to the
texts so far. The CLI's step is `graph.plan_edit` on REV's graph (names, scopes and the
Nix spec checked, the file edited through `ops.apply`); `text_step` is `ops.apply` alone.
"""

from __future__ import annotations

import json
import sys
from contextlib import nullcontext

from . import graph, ops
from .core import SCHEMA, AriadneError, emit, repo_lock, sha256, signals_raise, t

APPLIED, ALREADY, CLASH, PRECONDITION = "applied", "already", "clash", "precondition"


# --- input -------------------------------------------------------------------------------

def parse_input(text: str) -> tuple[list[dict], list[dict]]:
    """stdin → (local, upstream), each a list of canonical ops (`v` may be left out).
    Raises AriadneError replay_invalid (with `list` and `index`, or null for the
    document) or ops_version."""
    def bad(message, which=None, index=None):
        return AriadneError("replay_invalid", message, list=which, index=index)
    try:
        raw = json.loads(text)
    except ValueError as e:
        raise bad(t("replay.not_json", error=str(e)))
    if not isinstance(raw, dict) or not isinstance(raw.get("local"), list) \
            or not isinstance(raw.get("upstream", []), list):
        raise bad(t("replay.not_a_document"))
    out = []
    for which in ("local", "upstream"):
        got = []
        for i, item in enumerate(raw.get(which, [])):
            try:
                got.append(ops.from_json(item, need_version=False))
            except ops.OpError as e:
                code = e.code if e.code == "ops_version" else "replay_invalid"
                raise AriadneError(code, t("replay.bad_op", list=which, index=i, message=e.message),
                                   list=which, index=i)
        out.append(got)
    return out[0], out[1]


# --- classification (pure) ---------------------------------------------------------------

def text_step(base: dict):
    """A step over plain texts ({path: text or None}, REV's files): `ops.apply` alone."""
    def step(texts: dict, op: dict) -> dict:
        path = ops.target_file(op["target"])
        old = texts[path] if path in texts else base.get(path)
        new, status = ops.apply(old, op)
        return {"path": path, "created": base.get(path) is None, "old": "" if old is None else old, "new": new,
                "old_sha256": None, "status": graph.ALREADY if status == ops.ALREADY else graph.CHANGED}
    return step


def graph_step(doc, repo):
    """The CLI's step: `spec`'s own planning (graph.plan_edit, idempotent) on REV's graph
    and REV's files under `repo`."""
    def step(texts: dict, op: dict) -> dict:
        ref, value = graph.op_value(op["op"], dict(zip(ops.OP_ARGS[op["op"]], op["args"])))
        return graph.plan_edit(doc, op["op"], op["target"], ref, value, repo=repo, texts=texts, idempotent=True)
    return step


def _clash(op: dict, upstream: list[dict], held: list[tuple[int, dict]]) -> dict | None:
    for j, other in enumerate(upstream):
        if ops.commutes(op, other) == "clash":
            return {"with": "upstream", "index": j, "op": other}
    for j, other in held:
        if ops.commutes(op, other) != "independent":
            return {"with": "local", "index": j, "op": other}
    return None


def classify(local: list[dict], upstream: list[dict], step) -> tuple[list[dict], list[dict]]:
    """Each local op, in order, on the texts the ops before it left. Returns (results,
    files): results `{"index", "op", "status", "clash", "error"}`, and one entry per file
    that ends different `{path, created, old, new, diff, old_sha256, sha256}`, as
    `spec batch` plans them.

    In this order: `already` when the step says the file has its effect; `clash` when it
    clashes (`ops.commutes`) with an upstream op, or does not commute with an earlier
    local op that was not applied (moving it before that one would change their order);
    `precondition` when the step refuses it (`error`: the code and message `spec` gives);
    else `applied`. Clashing and refused ops are not applied and block nothing else."""
    texts, first, order, results, held = {}, {}, [], [], []
    for i, op in enumerate(local):
        entry = {"index": i, "op": op, "status": APPLIED, "clash": None, "error": None}
        try:
            edit, error = step(texts, op), None
        except AriadneError as e:
            edit, error = None, {"code": e.code, "message": e.message}
        if edit is not None and edit["status"] == graph.ALREADY:
            entry["status"] = ALREADY
        elif (clash := _clash(op, upstream, held)) is not None:
            entry.update(status=CLASH, clash=clash)
        elif error is not None:
            entry.update(status=PRECONDITION, error=error)
        else:
            if edit["path"] not in first:
                first[edit["path"]] = (edit["old"], edit["created"], edit["old_sha256"])
                order.append(edit["path"])
            texts[edit["path"]] = edit["new"]
        if entry["status"] in (CLASH, PRECONDITION):
            held.append((i, op))
        results.append(entry)
    files = []
    for path in order:
        old, created, old_sha = first[path]
        new = texts[path]
        if new != old:
            files.append({"path": path, "created": created, "old": old, "new": new,
                          "diff": graph._diff(path, old, new), "old_sha256": old_sha,
                          "sha256": sha256(new.encode("utf-8"))})
    return results, files


def pending(results: list[dict]) -> list[dict]:
    return [r["op"] for r in results if r["status"] == CLASH]


def applied(results: list[dict]) -> list[dict]:
    return [r["op"] for r in results if r["status"] == APPLIED]


# --- over a revision ---------------------------------------------------------------------

def run(config, local: list[dict], upstream: list[dict], *, onto: str, yes: bool, expect: dict | None = None,
        loader=None) -> tuple[list[dict], list[dict], dict, dict]:
    """Replay `local` over `onto` in a temporary worktree, evaluate the result once there
    (new errors against REV's graph: nothing is written) and, with `yes`, write it into
    the main checkout only if every touched file is as at REV (else graph_concurrent_edit).
    Returns (results, files, result, onto info); result as `spec batch`'s plus `checked`
    (whether the end evaluation ran). With `yes` everything runs under the repository's
    lock; the worktree is removed on every way out."""
    with signals_raise(), (repo_lock(config.repo) if yes else nullcontext()):
        graph.check_expect(config.repo, expect)
        with graph.base_checkout(config.repo, onto) as (tree, info):
            before = (loader or graph.load)(tree)
            results, files = classify(local, upstream, graph_step(before, tree.repo))
            if not files:
                return results, files, {**graph.NOTHING, "checked": False}, info
            result = graph._apply_files(tree, before, files, loader, cache=False)
        if not result["written"]:
            return results, files, {**result, "checked": True}, info
        if not yes:
            return results, files, {**result, "written": False, "checked": True}, info
        graph.check_expect(config.repo, expect)
        return results, files, {**graph._write_main(config, files, result, loader, onto), "checked": True}, info


def document(results, files, result, info) -> dict:
    return {"schema": SCHEMA, "op": "replay", "onto": info, "count": len(results), "results": results,
            "statuses": [r["status"] for r in results], "pending": pending(results),
            "files": [graph._file_doc(f) for f in files], **result, "ops": applied(results)}


# --- command line ------------------------------------------------------------------------

def _line(op: dict) -> str:
    return " ".join([op["op"], op["target"], *op["args"]])


def _cmd(args) -> int:
    config = graph.load_config(args.flake)
    try:
        expect = graph.parse_expect(args.expect)
        local, upstream = parse_input(sys.stdin.read())
        results, files, result, info = run(config, local, upstream, onto=args.onto, yes=args.yes, expect=expect)
    except AriadneError as e:
        if args.json:
            emit({"schema": SCHEMA, "op": "replay", "error": e.document()})
        else:
            print(f"ariadne: {e.message}", file=sys.stderr)
        return 2
    if args.json:
        emit(document(results, files, result, info))
        return graph._exit(result)
    print(t("replay.onto", rev=info["rev"], commit=info["commit"][:12]))
    for r in results:
        line = f"  {r['status']:<12} {_line(r['op'])}"
        if r["clash"]:
            line += "  " + t(f"replay.clash_{r['clash']['with']}", op=_line(r["clash"]["op"]))
        if r["error"]:
            line += "  " + r["error"]["message"]
        print(line)
    for f in files:
        print(f["diff"].rstrip("\n"))
    paths_ = ", ".join(f["path"] for f in files)
    if not files:
        print(t("graph.no_diff"))
    elif result["reverted"]:
        print(t("graph.batch_reverted", paths=paths_))
        graph._print_problems(result)
    elif result["failure"]:
        graph._print_problems(result)
    elif not args.yes:
        print(t("replay.checked"))
        print(t("graph.dry_run"))
    else:
        print(t("graph.batch_written", paths=paths_))
        graph._print_written(result)
    if pending(results):
        print(t("replay.pending", n=len(pending(results))))
    return graph._exit(result)


def register(spec_ops) -> None:
    """Adds `replay` to `spec`'s subcommands (graph.register calls it)."""
    p = spec_ops.add_parser("replay", help=t("replay.cmd"))
    p.add_argument("--onto", metavar="REV", required=True, help=t("replay.opt_onto"))
    p.add_argument("--yes", action="store_true", help=t("graph.opt_yes"))
    p.add_argument("--expect", action="append", metavar="PATH=SHA256", default=[], help=t("graph.opt_expect"))
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd)
