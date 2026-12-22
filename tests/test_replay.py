"""`ariadne spec replay --onto REV` (SPEC §1.9).

Pure properties over random ops on small spec files (the files of test_ops_props.py):
- local ops that commute with every upstream op, replayed over REV (upstream applied),
  give the same data as applying them before upstream (the other way to rebase);
- an op is `clash` exactly when it clashes with an upstream op (`ops.commutes`) or does
  not commute with an earlier local op that was held back, and is never applied then;
- replaying the result again applies nothing.
Then the CLI on a throwaway Git repository with the flake faked: preconditions from the
graph, the one evaluation at the end, --yes and --base's rule, the locks, and the
temporary worktree, which is gone on every way out. Seeds are fixed.
"""

import copy
import io
import itertools
import json
import os
import random
import shutil
import signal
import sys
import time
import tomllib

import pytest

from ariadne import cli, graph, ops, replay
from ariadne.core import AriadneError
from test_graph_cli import DOC, as_json, ariadne, repo, with_error  # noqa: F401  (repo is a fixture)
from test_graph_safety import commit, git, git_repo, tmp_tmpdir, tree_of, work, worktrees  # noqa: F401
from test_ops_props import FILES, random_op

STUDIO = "sets/studio.toml"
LAPTOP = "hosts/laptop/host.toml"
REAL_LOAD = graph.load  # the `repo` fixture fakes it; one test runs the real one on a fake nix
needs_git = pytest.mark.skipif(not shutil.which("git"), reason="needs git")


# --- pure --------------------------------------------------------------------------------

def norm(v):
    """Data with every list sorted: insertions land in the order they ran (SPEC §1.6)."""
    if isinstance(v, dict):
        return {k: norm(x) for k, x in v.items()}
    if isinstance(v, list):
        return sorted((norm(x) for x in v), key=lambda x: json.dumps(x, sort_keys=True))
    return v


def data(texts):
    return {p: norm(tomllib.loads(v)) for p, v in texts.items() if v is not None and v.strip()}


def valid_ops(rnd, texts, n):
    """n random ops that apply in order to `texts` (dropping those that do not)."""
    out, cur = [], dict(texts)
    for _ in range(n * 3):
        op = random_op(rnd)
        try:
            cur, _ = ops.apply_all(cur, [op])
        except ops.ReplayError:
            continue
        out.append(op)
        if len(out) == n:
            break
    return out


def after(texts, results_files):
    """`texts` with the files a classification wrote."""
    out = dict(texts)
    for f in results_files:
        out[f["path"]] = f["new"]
    return out


def replay_texts(base, local, upstream):
    rev, _ = ops.apply_all(base, upstream)
    results, files = replay.classify(local, upstream, replay.text_step(rev))
    return rev, results, after(rev, files)


@pytest.mark.parametrize("seed", range(60))
def test_commuting_local_ops_over_rev_equal_them_before_upstream(seed):
    rnd = random.Random(seed)
    upstream = valid_ops(rnd, FILES, rnd.randint(0, 5))
    local = [o for o in valid_ops(rnd, FILES, rnd.randint(1, 6))
             if all(ops.commutes(o, u) != "clash" for u in upstream)]
    try:
        first_local, _ = ops.apply_all(FILES, local)
        expected, _ = ops.apply_all(first_local, upstream)
    except ops.ReplayError:
        pytest.skip("upstream does not apply after these local ops")  # not a rebase case
    _, results, got = replay_texts(FILES, local, upstream)
    case = f"local={local} upstream={upstream}"
    assert all(r["status"] in (replay.APPLIED, replay.ALREADY) for r in results), case
    assert data(got) == data(expected), case
    assert replay.pending(results) == []


@pytest.mark.parametrize("seed", range(80))
def test_clash_is_what_commutes_says(seed):
    rnd = random.Random(seed)
    upstream = valid_ops(rnd, FILES, rnd.randint(1, 5))
    local = valid_ops(rnd, FILES, rnd.randint(1, 6))
    _, results, _ = replay_texts(FILES, local, upstream)
    held = []
    for r in results:
        op, case = r["op"], f"{r} upstream={upstream}"
        with_upstream = [u for u in upstream if ops.commutes(op, u) == "clash"]
        with_held = [h for h in held if ops.commutes(op, h) != "independent"]
        if r["status"] == replay.ALREADY:
            pass  # its effect is there already: nothing to order
        elif with_upstream or with_held:
            assert r["status"] == replay.CLASH, case
            assert ops.commutes(op, r["clash"]["op"]) != "independent", case
            source = upstream if r["clash"]["with"] == "upstream" else local
            assert source[r["clash"]["index"]] == r["clash"]["op"], case
        else:
            assert r["status"] in (replay.APPLIED, replay.PRECONDITION), case
        if r["status"] in (replay.CLASH, replay.PRECONDITION):
            held.append(op)
    assert replay.pending(results) == [r["op"] for r in results if r["status"] == replay.CLASH]
    assert replay.applied(results) == [r["op"] for r in results if r["status"] == replay.APPLIED]


def test_a_single_op_clashes_exactly_when_commutes_says_so():
    a = ops.canonical("add", "set:s", ["p.l", "x"])
    for other, want in ((ops.canonical("remove", "set:s", ["p.l", "x"]), replay.CLASH),
                        (ops.canonical("add", "set:s", ["p.l", "y"]), replay.APPLIED),
                        (ops.canonical("unset", "set:s", ["p.l"]), replay.CLASH),
                        (ops.canonical("add", "host:h", ["p.l", "x"]), replay.APPLIED)):
        _, results, _ = replay_texts(FILES, [a], [other])
        assert results[0]["status"] == want, other
        assert (want == replay.CLASH) == (ops.commutes(a, other) == "clash")
    _, results, _ = replay_texts(FILES, [a], [ops.canonical("add", "set:s", ["p.l", "x"])])
    assert results[0]["status"] == replay.ALREADY  # `same`: upstream did it


def test_a_clashing_op_blocks_nothing_but_what_depends_on_it():
    upstream = [ops.canonical("add", "host:h", ["p.l", "y"])]
    local = [ops.canonical("set", "host:h", ["p.l", '["z"]']),  # the whole list: clashes with upstream
             ops.canonical("add", "host:h", ["p.l", "new"]),    # fine with upstream, waits for the one above
             ops.canonical("set", "host:h", ["p.a", "5"])]      # independent: applied
    _, results, got = replay_texts(FILES, local, upstream)
    assert [r["status"] for r in results] == [replay.CLASH, replay.CLASH, replay.APPLIED]
    assert results[0]["clash"] == {"with": "upstream", "index": 0, "op": upstream[0]}
    assert results[1]["clash"] == {"with": "local", "index": 0, "op": local[0]}
    assert replay.pending(results) == local[:2] and replay.applied(results) == local[2:]
    doc = tomllib.loads(got["hosts/h/host.toml"])
    assert doc["p"]["a"] == 5 and doc["p"]["l"] == ["one", "two", "y"]


@pytest.mark.parametrize("seed", range(40))
def test_replaying_twice_is_replaying_once(seed):
    rnd = random.Random(seed)
    upstream = valid_ops(rnd, FILES, rnd.randint(0, 4))
    local = valid_ops(rnd, FILES, rnd.randint(1, 6))
    _, once, texts = replay_texts(FILES, local, upstream)
    again, files = replay.classify(local, upstream, replay.text_step(texts))
    case = f"local={local} upstream={upstream}"
    assert data(after(texts, files)) == data(texts), case
    assert replay.pending(again) == replay.pending(once), case
    # Ops that undo each other (attach z, detach z) run again, ending the same; when none
    # interact, the second time applies nothing at all.
    if all(ops.commutes(a, b) == "independent" for a, b in itertools.combinations(local, 2)):
        assert files == [] and replay.applied(again) == [], case


def test_an_op_that_cannot_apply_is_a_precondition():
    local = [ops.canonical("add", "host:h", ["p.a", "x"]),  # p.a is a scalar there
             ops.canonical("add", "host:h", ["p.l", "new"])]
    _, results, _ = replay_texts(FILES, local, [])
    assert results[0]["status"] == replay.PRECONDITION and results[0]["error"]["code"] == "ops_not_a_list"
    assert results[1]["status"] == replay.APPLIED


def test_the_input_document():
    op = {"v": 1, "op": "attach", "target": "set:s", "args": ["x"]}
    assert replay.parse_input(json.dumps({"local": [op]})) == ([op], [])
    assert replay.parse_input(json.dumps({"local": [], "upstream": [{k: v for k, v in op.items() if k != "v"}]}))[1] == [op]
    for text, code, where in (("nope", "replay_invalid", (None, None)), ("[]", "replay_invalid", (None, None)),
                              (json.dumps({"local": [{"op": "x"}]}), "replay_invalid", ("local", 0)),
                              (json.dumps({"local": [], "upstream": [op, {**op, "v": 2}]}), "ops_version",
                               ("upstream", 1))):
        with pytest.raises(AriadneError) as e:
            replay.parse_input(text)
        assert e.value.code == code and (e.value.fields["list"], e.value.fields["index"]) == where


# --- the graph's checks ------------------------------------------------------------------

def test_preconditions_come_from_revs_graph(repo):
    local = [ops.canonical("add", "host:gone", ["engine.extra", "x"]),
             ops.canonical("add", "set:studio", ["engine.nope", "x"]),
             ops.canonical("attach", "host:laptop", ["no-such-node"]),
             ops.canonical("add", "set:studio", ["engine.extra", "inkscape"]),
             ops.canonical("add", "set:studio", ["engine.extra", "gimp"])]
    results, files = replay.classify(local, [], replay.graph_step(DOC, repo))
    assert [r["status"] for r in results] == [replay.PRECONDITION] * 3 + [replay.APPLIED, replay.ALREADY]
    assert [r["error"]["code"] for r in results[:3]] == ["graph_unknown_host", "graph_unknown_slot",
                                                         "graph_unknown_node"]
    assert [f["path"] for f in files] == [STUDIO] and "inkscape" in files[0]["new"]


# --- over a revision (the CLI) -----------------------------------------------------------

def run_cli(monkeypatch, doc, *flags):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(doc)))
    return as_json("spec", "replay", *flags)


ADD = {"v": 1, "op": "add", "target": "set:studio", "args": ["engine.extra", "inkscape"]}
UP = {"v": 1, "op": "set", "target": "host:laptop", "args": ["engine.access", "true"]}


def upstream_commit(root):
    """REV: laptop's file changed upstream (UP), committed; HEAD stays at REV."""
    (root / LAPTOP).write_text((root / LAPTOP).read_text() + "\n[engine]\naccess = true\n")
    commit(root, "upstream")


@needs_git
def test_dry_run_evaluates_once_at_the_end_and_writes_nothing(git_repo, monkeypatch, tmp_tmpdir):
    upstream_commit(git_repo)
    seen = []

    def load(cfg):
        assert tree_of(cfg) != git_repo and worktrees(git_repo) == 2
        seen.append(tree_of(cfg))
        return copy.deepcopy(DOC)

    monkeypatch.setattr(graph, "load", load)
    before = work(git_repo)
    clash = {"v": 1, "op": "unset", "target": "host:laptop", "args": ["engine.access"]}
    code, doc = run_cli(monkeypatch, {"local": [ADD, clash], "upstream": [UP]}, "--onto", "HEAD")
    assert code == 0 and doc["op"] == "replay" and doc["count"] == 2
    assert doc["statuses"] == ["applied", "clash"] and doc["pending"] == [clash] and doc["ops"] == [ADD]
    assert doc["results"][1]["clash"] == {"with": "upstream", "index": 0, "op": UP}
    assert doc["checked"] is True and doc["written"] is False and doc["reverted"] is False
    assert [f["file"] for f in doc["files"]] == [STUDIO] and "+extra = [\"gimp\", \"inkscape\"]" in doc["files"][0]["diff"]
    assert doc["onto"]["commit"] == git(git_repo, "rev-parse", "HEAD").strip()
    assert len(seen) == 2  # REV's graph, then once with every applied op
    assert work(git_repo) == before and worktrees(git_repo) == 1 and list(tmp_tmpdir.iterdir()) == []


@needs_git
def test_yes_writes_into_the_main_checkout_under_the_lock(git_repo, monkeypatch, tmp_tmpdir):
    (git_repo / "hosts/desktop/host.toml").write_text((git_repo / "hosts/desktop/host.toml").read_text() + "# wip\n")
    monkeypatch.setattr(graph, "load", lambda cfg: copy.deepcopy(DOC))
    locked = []
    real = replay.repo_lock
    monkeypatch.setattr(replay, "repo_lock", lambda r: locked.append(r) or real(r))
    code, doc = run_cli(monkeypatch, {"local": [ADD], "upstream": []}, "--onto", "HEAD", "--yes")
    assert code == 0 and doc["written"] and doc["ops"] == [ADD] and locked == [git_repo]
    assert "inkscape" in (git_repo / STUDIO).read_text()
    assert "# wip" in (git_repo / "hosts/desktop/host.toml").read_text()  # untouched files stay
    assert worktrees(git_repo) == 1 and list(tmp_tmpdir.iterdir()) == []


@needs_git
def test_yes_refuses_a_touched_file_that_differs_from_rev(git_repo, monkeypatch, tmp_tmpdir):
    (git_repo / STUDIO).write_text((git_repo / STUDIO).read_text() + "# uncommitted\n")
    before = work(git_repo)
    monkeypatch.setattr(graph, "load", lambda cfg: copy.deepcopy(DOC))
    code, doc = run_cli(monkeypatch, {"local": [ADD], "upstream": []}, "--onto", "HEAD", "--yes")
    assert code == 1 and doc["written"] is False and doc["failure"]["code"] == "graph_concurrent_edit"
    assert doc["failure"]["paths"] == [STUDIO]
    assert work(git_repo) == before and worktrees(git_repo) == 1 and list(tmp_tmpdir.iterdir()) == []


@needs_git
@pytest.mark.parametrize("yes", [False, True])
def test_new_errors_at_the_end_write_nothing(git_repo, monkeypatch, tmp_tmpdir, yes):
    before = work(git_repo)
    loads = iter([copy.deepcopy(DOC), with_error("error[x]: broken")])
    monkeypatch.setattr(graph, "load", lambda cfg: next(loads))
    flags = ["--onto", "HEAD"] + (["--yes"] if yes else [])
    code, doc = run_cli(monkeypatch, {"local": [ADD], "upstream": []}, *flags)
    assert code == 1 and doc["reverted"] and not doc["written"] and doc["checked"]
    assert doc["new_errors"] == [{"host": "desktop", "message": "error[x]: broken"}]
    assert work(git_repo) == before and worktrees(git_repo) == 1 and list(tmp_tmpdir.iterdir()) == []
    assert not graph.cache_path().exists()  # the checkout's graphs never reach the cache


@needs_git
def test_nothing_to_apply_does_not_evaluate_again(git_repo, monkeypatch, tmp_tmpdir):
    calls = []
    monkeypatch.setattr(graph, "load", lambda cfg: calls.append(1) or copy.deepcopy(DOC))
    gimp = {**ADD, "args": ["engine.extra", "gimp"]}
    code, doc = run_cli(monkeypatch, {"local": [gimp], "upstream": []}, "--onto", "HEAD", "--yes")
    assert code == 0 and doc["statuses"] == ["already"] and doc["files"] == [] and doc["ops"] == []
    assert doc["checked"] is False and doc["written"] is False and len(calls) == 1
    assert worktrees(git_repo) == 1


@needs_git
def test_the_result_is_what_spec_batch_writes_on_rev(git_repo, monkeypatch, tmp_tmpdir):
    """The replayed ops, written, equal `spec batch --idempotent --base REV` of the ops
    replay applied: one implementation of the file step."""
    monkeypatch.setattr(graph, "load", lambda cfg: copy.deepcopy(DOC))
    local = [ADD, {"v": 1, "op": "off", "target": "host:laptop", "args": ["tui"]},
             {"v": 1, "op": "add", "target": "set:fresh", "args": ["engine.extra", "a"]}]
    code, doc = run_cli(monkeypatch, {"local": local, "upstream": []}, "--onto", "HEAD", "--yes")
    assert code == 0 and doc["ops"] == local
    replayed = work(git_repo)
    git(git_repo, "checkout", "-q", "--", ".")
    os.remove(git_repo / "sets/fresh.toml")
    git(git_repo, "reset", "-q")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(local)))
    code, _ = as_json("spec", "batch", "--yes", "--idempotent", "--base", "HEAD")
    assert code == 0 and work(git_repo) == replayed


@needs_git
@pytest.mark.parametrize("how", ["error", "ctrl-c", "sigterm"])
def test_the_worktree_is_removed_on_any_way_out(git_repo, monkeypatch, tmp_tmpdir, how):
    def load(cfg):
        assert tree_of(cfg) != git_repo and worktrees(git_repo) == 2
        if how == "error":
            raise AriadneError("graph_eval_failed", "boom")
        if how == "ctrl-c":
            raise KeyboardInterrupt
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(5)
        pytest.fail("SIGTERM did not interrupt")

    monkeypatch.setattr(graph, "load", load)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"local": [ADD]})))
    old = signal.getsignal(signal.SIGTERM)
    code, _ = ariadne("spec", "replay", "--onto", "HEAD", "--yes")
    assert code == {"error": 2, "ctrl-c": 130, "sigterm": 128 + signal.SIGTERM}[how]
    assert worktrees(git_repo) == 1 and list(tmp_tmpdir.iterdir()) == []
    assert signal.getsignal(signal.SIGTERM) == old


@needs_git
def test_bad_onto_and_bad_input(git_repo, monkeypatch, tmp_tmpdir):
    code, doc = run_cli(monkeypatch, {"local": [ADD]}, "--onto", "no-such-rev")
    assert code == 2 and doc["error"]["code"] == "graph_bad_base"
    code, doc = run_cli(monkeypatch, {"local": "x"}, "--onto", "HEAD")
    assert code == 2 and doc["error"]["code"] == "replay_invalid" and doc["op"] == "replay"
    code, doc = run_cli(monkeypatch, {"local": [ADD]}, "--onto", "HEAD", "--expect", f"{STUDIO}=absent")
    assert code == 2 and doc["error"]["code"] == "graph_stale"
    assert worktrees(git_repo) == 1 and list(tmp_tmpdir.iterdir()) == []


def fake_nix(tmp_path, monkeypatch):
    """A `nix` on PATH that records its argv and its directory, and prints the fixture."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "nix-calls.ndjson"
    script = bindir / "nix"
    script.write_text(f"#!{sys.executable}\nimport json, os, sys\n"
                      f"open({str(log)!r}, 'a').write(json.dumps([os.getcwd(), sys.argv[1:]]) + '\\n')\n"
                      f"sys.stdout.write({json.dumps(json.dumps(DOC))})\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    return log


@needs_git
def test_every_evaluation_reads_the_reference_lock(git_repo, monkeypatch, tmp_tmpdir, tmp_path):
    monkeypatch.setattr(graph, "load", REAL_LOAD)
    log = fake_nix(tmp_path, monkeypatch)
    lock = tmp_path / "machine.lock"
    lock.write_text("{}")
    monkeypatch.setenv(graph.LOCK_ENV, str(lock))
    code, doc = run_cli(monkeypatch, {"local": [ADD]}, "--onto", "HEAD")
    assert code == 0 and doc["checked"]
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(calls) == 2
    for cwd, argv in calls:
        assert cwd != str(git_repo)  # in the temporary worktree
        assert argv[argv.index("--reference-lock-file") + 1] == str(lock.resolve())
    monkeypatch.setenv(graph.LOCK_ENV, str(tmp_path / "missing.lock"))
    code, doc = run_cli(monkeypatch, {"local": [ADD]}, "--onto", "HEAD")
    assert code == 2 and doc["error"]["code"] == "graph_bad_lock"
    assert worktrees(git_repo) == 1 and list(tmp_tmpdir.iterdir()) == []


def test_commands_delegates_it_through_spec():
    parser = cli.build_parser()
    sub = parser._subparsers._group_actions[0]
    assert "spec" in cli.commands_doc(sub)["commands"]
    spec_ops = sub.choices["spec"]._subparsers._group_actions[0].choices
    assert "replay" in spec_ops


@needs_git
def test_text_output(git_repo, monkeypatch, tmp_tmpdir):
    monkeypatch.setattr(graph, "load", lambda cfg: copy.deepcopy(DOC))
    clash = {"v": 1, "op": "remove", "target": "set:studio", "args": ["engine.extra", "inkscape"]}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"local": [ADD], "upstream": [clash]})))
    code, out = ariadne("spec", "replay", "--onto", "HEAD")
    assert code == 0 and "clash" in out and "clashes with upstream" in out and "pending" in out
