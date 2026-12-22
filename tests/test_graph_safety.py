"""Edits that other writers cannot spoil (SPEC §1.4): owned nodes in `use`, undo that
leaves foreign edits alone, --base, the per-repository lock, --expect and --idempotent.

Same fixture as test_graph_cli.py; tests that need git get a repository of their own.
"""

import copy
import fcntl
import hashlib
import io
import json
import os
import random
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest

from ariadne import core, graph
from ariadne.core import AriadneError
from test_graph_cli import DOC, as_json, ariadne, config, repo, with_error  # noqa: F401  (repo is a fixture)
from test_graph_batch import POOL, snapshot, valid_batch

DESKTOP = "hosts/desktop/host.toml"
LAPTOP = "hosts/laptop/host.toml"
STUDIO = "sets/studio.toml"
needs_git = pytest.mark.skipif(not shutil.which("git"), reason="needs git")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def batch(monkeypatch, edits, *flags):
    text = edits if isinstance(edits, str) else json.dumps(edits)
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    return as_json("spec", "batch", *flags)


def ops_of(edits):
    return graph.parse_batch(json.dumps(edits))


# --- 0. an owned node is never in `use` -----------------------------------------------

@pytest.mark.parametrize("target", ["host:desktop", "user:alice", "user:alice@laptop", "set:old"])
def test_attaching_an_owned_node_is_refused_naming_its_origin(repo, target):
    before = snapshot(repo)
    code, doc = as_json("spec", "attach", target, "tui/aliases", "--yes")
    assert code == 2 and doc["error"]["code"] == "graph_owned_in_use"
    assert "`tui`" in doc["error"]["message"] and "fragment" in doc["error"]["message"]
    assert snapshot(repo) == before


def test_an_owned_node_in_a_batch_fails_it_with_its_index(repo, monkeypatch):
    code, doc = batch(monkeypatch, [{"op": "attach", "target": "host:laptop", "args": ["engine"]},
                                    {"op": "attach", "target": "set:studio", "args": ["tui/aliases"]}], "--yes")
    assert code == 2 and doc["error"]["code"] == "graph_owned_in_use" and doc["error"]["index"] == 1


def test_an_owned_node_may_still_be_cut_and_a_stray_one_detached(repo):
    assert 'off = ["tui/aliases"]' in graph.plan_edit(DOC, "off", "host:laptop", None, "tui/aliases", repo=repo)["new"]
    (repo / LAPTOP).write_text('users = ["alice"]\nuse = ["tui/aliases"]\n')
    assert graph.plan_edit(DOC, "detach", "host:laptop", None, "tui/aliases", repo=repo)["new"] == 'users = ["alice"]\n'


def test_owned_in_use_has_a_message_in_every_language():
    from ariadne import i18n
    for lang in i18n.available():
        assert "{origin}" in i18n.catalog(lang)["graph.owned_in_use"]
        assert "compiler.owned_in_use" in i18n.catalog(lang)


# --- 1. undo leaves foreign edits alone -----------------------------------------------

def foreign_then(path: Path, data: bytes, doc_or_error):
    """A loader that, while Ariadne evaluates, has someone else write `path`."""
    def load(cfg):
        if data is None:
            path.unlink()
        else:
            path.write_bytes(data)
        if isinstance(doc_or_error, Exception):
            raise doc_or_error
        return doc_or_error
    return load


@pytest.mark.parametrize("cause", ["new_error", "eval_failed"])
def test_a_file_written_by_someone_else_meanwhile_is_not_restored(repo, cause):
    ops = ops_of([{"op": "on", "target": "host:desktop", "args": ["tui/aliases"]},
                  {"op": "add", "target": "set:studio", "args": ["engine.extra", "inkscape"]}])
    studio_before = (repo / STUDIO).read_bytes()
    theirs = b'users = ["alice"]\nuse = ["studio", "engine"]\n'
    err = AriadneError("graph_eval_failed", "syntax error") if cause == "eval_failed" else with_error("error[x]: broken")
    files, result = graph.run_batch(config(repo), ops, yes=True,
                                    loader=iter_loader(DOC, foreign_then(repo / DESKTOP, theirs, err), DOC))
    assert result["written"] is False and result["reverted"] is True
    f = result["failure"]
    assert f["code"] == "graph_concurrent_edit" and f["paths"] == [DESKTOP] and DESKTOP in f["message"]
    assert f["cause"] == ({"code": "graph_eval_failed", "message": "syntax error"} if cause == "eval_failed" else None)
    assert (repo / DESKTOP).read_bytes() == theirs  # theirs, untouched
    assert (repo / STUDIO).read_bytes() == studio_before  # ours, undone


def iter_loader(*steps):
    """Loaders in turn: a doc is returned, a function is called."""
    it = iter(steps)

    def load(cfg):
        step = next(it)
        return step(cfg) if callable(step) else copy.deepcopy(step)
    return load


def test_a_new_file_someone_else_changed_or_removed_is_left_alone(repo):
    path = repo / "sets/fresh.toml"
    for data in (b"# mine now\n", None):
        ops = ops_of([{"op": "add", "target": "set:fresh", "args": ["engine.extra", "a"]}])
        _, result = graph.run_batch(config(repo), ops, yes=True,
                                    loader=iter_loader(DOC, foreign_then(path, data, with_error("error[x]: broken")), DOC))
        assert result["failure"]["paths"] == ["sets/fresh.toml"]
        assert (path.read_bytes() if path.exists() else None) == data
        path.unlink(missing_ok=True)


def test_the_cache_is_evaluated_again_after_a_partial_undo(repo, monkeypatch):
    marker = copy.deepcopy(DOC)
    marker["hosts"]["laptop"]["use"] = ["theirs"]
    loads = iter_loader(DOC, foreign_then(repo / DESKTOP, b'users = ["alice"]\n', with_error("e")), marker)
    monkeypatch.setattr(graph, "load", loads)
    code, doc = as_json("spec", "on", "host:desktop", "tui/aliases", "--yes")
    assert code == 1 and doc["failure"]["code"] == "graph_concurrent_edit"
    assert json.loads(graph.cache_path().read_text()) == marker


def test_a_file_that_changed_between_planning_and_writing_is_not_written(repo):
    e = graph.plan_edit(DOC, "add", "set:studio", "engine.extra", "inkscape", repo=repo)
    other = graph.plan_edit(DOC, "on", "host:desktop", None, "tui/aliases", repo=repo)
    (repo / STUDIO).write_text("# changed meanwhile\n")
    desk = (repo / DESKTOP).read_bytes()
    result = graph.apply_edit(config(repo), DOC, other, loader=lambda c: DOC)
    assert result["written"]  # the other file is fine
    (repo / DESKTOP).write_bytes(desk)
    result = graph._apply_files(config(repo), DOC, [other, e], loader=lambda c: pytest.fail("evaluated"))
    assert result["failure"]["code"] == "graph_concurrent_edit" and result["failure"]["paths"] == [STUDIO]
    assert result["written"] is False
    assert (repo / STUDIO).read_text() == "# changed meanwhile\n" and (repo / DESKTOP).read_bytes() == desk


# --- 3. the lock is per repository -----------------------------------------------------

def git(root, *argv):
    return subprocess.run(["git", "-C", str(root), *argv], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def git_repo(repo):
    git(repo, "init", "-q")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "start")
    return repo


def commit(root, message="more"):
    git(root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qam", message)


@needs_git
def test_every_worktree_of_a_repository_shares_one_lock(git_repo, tmp_path):
    other = tmp_path / "other-tree"
    git(git_repo, "worktree", "add", "-q", "--detach", str(other))
    lock = core.lock_path(git_repo)
    assert lock == (git_repo / ".git" / "ariadne.flock").resolve()
    assert core.lock_path(other) == lock
    (git_repo / "sub").mkdir()
    assert core.lock_path(git_repo / "sub") == lock  # a flake below the top of the checkout


def test_outside_git_the_lock_is_keyed_by_the_path(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    assert core.lock_path(a) != core.lock_path(b)
    assert core.lock_path(a) == core.lock_path(tmp_path / "x" / ".." / "a")
    assert core.lock_path(a).parent == core.paths().state_dir / "locks"


def test_an_edit_waits_for_whoever_holds_the_lock(repo, monkeypatch):
    held = os.open(core.lock_path(repo), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(held, fcntl.LOCK_EX)  # what nixctl does while it commits
    done = threading.Event()
    ops = ops_of([{"op": "add", "target": "set:studio", "args": ["engine.extra", "inkscape"]}])

    def edit():
        graph.run_batch(config(repo), ops, yes=True, loader=lambda c: copy.deepcopy(DOC))
        done.set()

    th = threading.Thread(target=edit)
    th.start()
    time.sleep(0.3)
    assert not done.is_set() and "inkscape" not in (repo / STUDIO).read_text()
    fcntl.flock(held, fcntl.LOCK_UN)
    os.close(held)
    th.join(10)
    assert done.is_set() and "inkscape" in (repo / STUDIO).read_text()


def test_files_are_read_under_the_lock_after_the_first_evaluation(repo):
    """Someone who writes while Ariadne evaluates is planned on, not clobbered."""
    theirs = 'users = ["alice"]\nuse = ["studio"]\noff = ["tui/aliases"]\n# theirs\n'

    def first(cfg):
        (repo / DESKTOP).write_text(theirs)
        return copy.deepcopy(DOC)

    ops = ops_of([{"op": "attach", "target": "host:desktop", "args": ["engine"]}])
    _, result = graph.run_batch(config(repo), ops, yes=True, loader=iter_loader(first, DOC))
    assert result["written"] and "# theirs" in (repo / DESKTOP).read_text()


# --- 4. --expect -------------------------------------------------------------------------

def test_expect_matching_writes_and_reports_hashes(repo):
    old = (repo / STUDIO).read_bytes()
    code, doc = as_json("spec", "add", "set:studio", "engine.extra", "inkscape", "--yes",
                        "--expect", f"{STUDIO}={digest(old)}", "--expect", "sets/none.toml=absent")
    assert code == 0 and doc["written"] and doc["status"] == "changed"
    assert doc["old_sha256"] == digest(old) and doc["sha256"] == digest((repo / STUDIO).read_bytes())


@pytest.mark.parametrize("yes", [False, True])
def test_expect_stale_writes_nothing(repo, yes):
    before = snapshot(repo)
    code, doc = as_json("spec", "add", "set:studio", "engine.extra", "inkscape", *(["--yes"] if yes else []),
                        "--expect", f"{STUDIO}={'0' * 64}", "--expect", f"{DESKTOP}=absent")
    assert code == 2 and doc["error"]["code"] == "graph_stale" and doc["error"]["paths"] == [DESKTOP, STUDIO]
    assert snapshot(repo) == before


@pytest.mark.parametrize("value", ["sets/studio.toml", "sets/studio.toml=xyz", "/etc/x=absent", "../x=absent",
                                   "=absent"])
def test_bad_expect(repo, value):
    code, doc = as_json("spec", "add", "set:studio", "engine.extra", "inkscape", "--expect", value)
    assert code == 2 and doc["error"]["code"] == "graph_bad_expect"


def test_expect_in_the_batch_document(repo, monkeypatch):
    before = snapshot(repo)
    edits = [{"op": "add", "target": "set:studio", "args": ["engine.extra", "inkscape"]}]
    code, doc = batch(monkeypatch, {"edits": edits, "expect": {STUDIO: "f" * 64}}, "--yes")
    assert code == 2 and doc["op"] == "batch" and doc["error"] == {
        "code": "graph_stale", "message": doc["error"]["message"], "paths": [STUDIO], "index": None}
    assert snapshot(repo) == before
    code, doc = batch(monkeypatch, {"edits": edits, "expect": {STUDIO: digest(before[STUDIO]), "sets/no.toml": None}},
                      "--yes")
    assert code == 0 and doc["written"] and doc["files"][0]["old_sha256"] == digest(before[STUDIO])
    code, doc = batch(monkeypatch, {"edits": edits, "expect": []})
    assert code == 2 and doc["error"]["code"] == "graph_batch_invalid"


def test_expect_is_checked_again_after_the_first_evaluation(repo):
    old = (repo / STUDIO).read_bytes()

    def first(cfg):
        (repo / STUDIO).write_text("# changed while evaluating\n")
        return copy.deepcopy(DOC)

    ops = ops_of([{"op": "add", "target": "set:studio", "args": ["engine.extra", "inkscape"]}])
    with pytest.raises(AriadneError) as e:
        graph.run_batch(config(repo), ops, yes=True, expect={STUDIO: digest(old)}, loader=iter_loader(first, DOC))
    assert e.value.code == "graph_stale"
    assert (repo / STUDIO).read_text() == "# changed while evaluating\n"


# --- 5. --idempotent ---------------------------------------------------------------------

@pytest.mark.parametrize("op,target,args", [
    ("attach", "set:studio", ["base"]), ("detach", "set:studio", ["tui"]), ("off", "host:desktop", ["tui/aliases"]),
    ("on", "host:laptop", ["tui"]), ("add", "set:studio", ["engine.extra", "gimp"]),
    ("remove", "set:studio", ["engine.extra", "nope"]), ("unset", "user:alice", ["engine.access"]),
    ("detach", "user:alice@laptop", ["studio"]),  # a file that does not exist: not created
])
def test_idempotent_reports_already_and_writes_nothing(repo, monkeypatch, op, target, args):
    before = snapshot(repo)
    code, doc = as_json("spec", op, target, *args, "--yes")
    assert code == 2 and doc["error"]["code"] == "graph_noop"  # normal mode: unchanged
    calls = []
    monkeypatch.setattr(graph, "load", lambda cfg: calls.append(1) or copy.deepcopy(DOC))
    code, doc = as_json("spec", op, target, *args, "--yes", "--idempotent")
    assert code == 0 and doc["status"] == "already" and doc["written"] is False and doc["diff"] == ""
    assert doc["created"] is False and len(calls) == 1  # no second evaluation
    assert snapshot(repo) == before
    code, out = ariadne("spec", op, target, *args, "--idempotent")
    assert code == 0 and "Already so" in out


def test_set_to_the_value_it_has_is_already_only_when_idempotent(repo):
    (repo / STUDIO).write_text('[engine]\nextra = ["gimp"]\naccess = true\n')
    same = graph.plan_edit(DOC, "set", "set:studio", "engine.access", True, repo=repo, idempotent=True)
    assert same["status"] == "already"
    assert graph.plan_edit(DOC, "set", "set:studio", "engine.access", True, repo=repo)["status"] == "changed"
    # true is not 1: a different TOML value
    (repo / STUDIO).write_text('[engine]\nextra = ["gimp"]\naccess = 1\n')
    assert graph.plan_edit(DOC, "set", "set:studio", "engine.access", True, repo=repo, idempotent=True)["status"] == "changed"


def test_a_batch_reports_the_status_of_every_edit(repo, monkeypatch):
    code, doc = batch(monkeypatch, [{"op": "add", "target": "set:studio", "args": ["engine.extra", "inkscape"]},
                                    {"op": "add", "target": "set:studio", "args": ["engine.extra", "inkscape"]},
                                    {"op": "off", "target": "host:desktop", "args": ["tui/aliases"]}],
                      "--idempotent", "--yes")
    assert code == 0 and doc["statuses"] == ["changed", "already", "already"]
    assert [f["file"] for f in doc["files"]] == [STUDIO] and doc["written"]


def random_ops(rng):
    return [graph.parse_batch(json.dumps([{"op": o, "target": tg, "args": a}]))[0]
            for o, tg, a in (rng.choice(POOL) for _ in range(rng.randint(1, 10)))]


@pytest.mark.parametrize("seed", range(30))
def test_each_edit_applied_twice_is_applied_once(repo, seed):
    """Property: with --idempotent, a second run of any edit changes nothing and says
    `already`, whatever the files were before."""
    for op, target, args in random_ops(random.Random(seed)):
        ref, value = graph.op_value(op, args)
        try:
            first = graph.plan_edit(DOC, op, target, ref, value, repo=repo, idempotent=True)
        except AriadneError:
            continue  # refused for another reason (a slot Nix decides, the wrong scope…)
        if first["status"] == "changed":
            graph._apply_files(config(repo), DOC, [first], loader=lambda c: DOC)
        once = snapshot(repo)
        again = graph.plan_edit(DOC, op, target, ref, value, repo=repo, idempotent=True)
        assert again["status"] == "already", (op, target, args)
        assert snapshot(repo) == once


@pytest.mark.parametrize("seed", range(30))
def test_a_batch_with_every_edit_twice_equals_it_once(tmp_path, repo, seed):
    ops = random_ops(random.Random(seed))
    try:
        once = graph.plan_batch_status(DOC, ops, repo=repo, idempotent=True)
    except graph.BatchError:
        pytest.skip("an edit refused for another reason")
    doubled = [x for op in ops for x in (op, op)]
    files, statuses = graph.plan_batch_status(DOC, doubled, repo=repo, idempotent=True)
    assert files == once[0]
    assert statuses[0::2] == once[1] and set(statuses[1::2]) == {"already"}


def test_statuses_without_idempotent_are_all_changed(repo, monkeypatch):
    code, doc = batch(monkeypatch, [{"op": "add", "target": "set:studio", "args": ["engine.extra", "x"]}])
    assert code == 0 and doc["statuses"] == ["changed"] and doc["base"] is None


# --- 2. --base ---------------------------------------------------------------------------

def tree_of(cfg) -> Path:
    return Path(cfg.repo)


@pytest.fixture
def tmp_tmpdir(tmp_path, monkeypatch):
    d = tmp_path / "tmp"
    d.mkdir()
    monkeypatch.setenv("TMPDIR", str(d))
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", None)
    return d


def work(root) -> dict:
    """The checkout's files, without git's own."""
    return {p: d for p, d in snapshot(root).items() if not p.startswith(".git/")}


def worktrees(root) -> int:
    return git(root, "worktree", "list", "--porcelain").count("worktree ")


@needs_git
def test_base_checks_on_a_clean_checkout_and_writes_into_the_main_one(git_repo, monkeypatch, tmp_tmpdir):
    # Uncommitted: laptop uses something that does not exist (it would break the build).
    (git_repo / LAPTOP).write_text('users = ["alice"]\nuse = ["broken"]\n')
    seen = []
    main_doc = copy.deepcopy(DOC)
    main_doc["hosts"]["laptop"]["use"] = ["broken"]

    def load(cfg):
        root = tree_of(cfg)
        seen.append(root)
        if root == git_repo:
            return copy.deepcopy(main_doc)
        assert "broken" not in (root / LAPTOP).read_text()  # the checkout is REV's, not the dirty one
        return copy.deepcopy(DOC)

    monkeypatch.setattr(graph, "load", load)
    code, doc = batch(monkeypatch, [{"op": "add", "target": "set:studio", "args": ["engine.extra", "inkscape"]},
                                    {"op": "add", "target": "set:fresh", "args": ["engine.extra", "a"]}],
                      "--yes", "--base", "HEAD")
    assert code == 0 and doc["written"] and doc["base"]["rev"] == "HEAD"
    assert doc["base"]["commit"] == git(git_repo, "rev-parse", "HEAD").strip()
    assert "inkscape" in (git_repo / STUDIO).read_text() and (git_repo / "sets/fresh.toml").exists()
    assert "sets/fresh.toml" in git(git_repo, "ls-files")  # registered in the main checkout
    assert "broken" in (git_repo / LAPTOP).read_text()  # other uncommitted changes stay
    assert seen[-1] == git_repo and all(s != git_repo for s in seen[:-1])
    assert json.loads(graph.cache_path().read_text()) == main_doc  # the main checkout's graph
    assert worktrees(git_repo) == 1 and list(tmp_tmpdir.iterdir()) == []


@needs_git
def test_base_refuses_a_file_that_differs_from_rev(git_repo, monkeypatch, tmp_tmpdir):
    (git_repo / STUDIO).write_text((git_repo / STUDIO).read_text() + "# uncommitted\n")
    before = work(git_repo)
    monkeypatch.setattr(graph, "load", lambda cfg: copy.deepcopy(DOC))
    code, doc = as_json("spec", "add", "set:studio", "engine.extra", "inkscape", "--yes", "--base", "HEAD")
    assert code == 1 and doc["written"] is False and doc["failure"]["code"] == "graph_concurrent_edit"
    assert doc["failure"]["paths"] == [STUDIO]
    assert work(git_repo) == before and worktrees(git_repo) == 1 and list(tmp_tmpdir.iterdir()) == []


@needs_git
def test_base_that_breaks_the_build_touches_nothing(git_repo, monkeypatch, tmp_tmpdir):
    before = work(git_repo)
    loads = iter([copy.deepcopy(DOC), with_error("error[x]: broken")])
    monkeypatch.setattr(graph, "load", lambda cfg: next(loads))
    code, doc = as_json("spec", "off", "host:laptop", "tui", "--yes", "--base", "HEAD")
    assert code == 1 and doc["reverted"] and not doc["written"]
    assert work(git_repo) == before and worktrees(git_repo) == 1 and list(tmp_tmpdir.iterdir()) == []
    assert not graph.cache_path().exists()  # the checkout's graphs never reach the cache


@needs_git
@pytest.mark.parametrize("rev,code", [("no-such-rev", "graph_bad_base"), ("--help", "graph_bad_base")])
def test_bad_base(git_repo, rev, code):
    code_, doc = as_json("spec", "add", "set:studio", "engine.extra", "x", f"--base={rev}")
    assert code_ == 2 and doc["error"]["code"] == code


def test_base_needs_git(repo):
    code, doc = as_json("spec", "add", "set:studio", "engine.extra", "x", "--base", "HEAD")
    assert code == 2 and doc["error"]["code"] == "graph_base_needs_git"


@needs_git
@pytest.mark.parametrize("how", ["error", "ctrl-c", "sigterm"])
def test_the_checkout_is_removed_on_any_way_out(git_repo, monkeypatch, tmp_tmpdir, how):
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
    old = signal.getsignal(signal.SIGTERM)
    code, _ = ariadne("spec", "add", "set:studio", "engine.extra", "x", "--yes", "--base", "HEAD")
    assert code == {"error": 2, "ctrl-c": 130, "sigterm": 128 + signal.SIGTERM}[how]
    assert worktrees(git_repo) == 1 and list(tmp_tmpdir.iterdir()) == []
    assert signal.getsignal(signal.SIGTERM) == old


@needs_git
@pytest.mark.parametrize("seed", range(12))
def test_base_equals_applying_on_a_clean_checkout_of_rev(git_repo, tmp_path, monkeypatch, tmp_tmpdir, seed):
    """Property: with other uncommitted changes around, --base REV writes exactly what the
    same batch writes on a clean checkout of REV, and leaves every other file alone."""
    rng = random.Random(seed)
    ops = valid_batch(rng, git_repo)
    files = graph.plan_batch(DOC, ops, repo=git_repo)
    touched = {f["path"] for f in files}
    # Dirty the main checkout, but not the files the batch touches.
    candidates = sorted(p for p in snapshot(git_repo) if not p.startswith(".git/") and p not in touched)
    for p in rng.sample(candidates, k=min(2, len(candidates))):
        (git_repo / p).write_text((git_repo / p).read_text() + f"# local {seed}\n")
    dirty = snapshot(git_repo)

    clean = tmp_path / "clean"
    git(git_repo, "worktree", "add", "-q", "--detach", str(clean), "HEAD")
    _, ok = graph.run_batch(config(clean), ops, yes=True, loader=lambda c: DOC)
    expected = snapshot(clean)
    git(git_repo, "worktree", "remove", "--force", str(clean))

    _, result = graph.run_batch(config(git_repo), ops, yes=True, base="HEAD", loader=lambda c: DOC)
    assert result["written"] is ok["written"]
    after = snapshot(git_repo)
    for p in touched:
        assert after.get(p) == expected.get(p), p
    for p, data in dirty.items():
        if p not in touched and not p.startswith(".git/"):
            assert after[p] == data, p
    assert worktrees(git_repo) == 1 and list(tmp_tmpdir.iterdir()) == []


@pytest.mark.parametrize("how", ["ctrl-c", "sigterm"])
def test_an_edit_interrupted_before_its_check_is_undone(repo, monkeypatch, how):
    before = snapshot(repo)

    def second(cfg):
        assert "inkscape" in (repo / STUDIO).read_text()  # written, being checked
        if how == "ctrl-c":
            raise KeyboardInterrupt
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(5)
        pytest.fail("SIGTERM did not interrupt")

    monkeypatch.setattr(graph, "load", iter_loader(DOC, second))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps([
        {"op": "add", "target": "set:studio", "args": ["engine.extra", "inkscape"]},
        {"op": "add", "target": "set:fresh/new", "args": ["engine.extra", "a"]}])))
    code, _ = ariadne("spec", "batch", "--yes")
    assert code == {"ctrl-c": 130, "sigterm": 128 + signal.SIGTERM}[how]
    assert snapshot(repo) == before and not (repo / "sets/fresh").exists()


@needs_git
def test_a_checkout_of_the_working_tree_has_its_uncommitted_files(git_repo, tmp_tmpdir):
    """base_checkout(repo, None): HEAD plus what Git sees changed (staged, unstaged,
    intent-to-add), not what it does not know; the scope warning evaluates there."""
    (git_repo / STUDIO).write_text((git_repo / STUDIO).read_text() + "# unstaged\n")
    (git_repo / LAPTOP).write_text('users = ["alice"]\n# staged\n')
    git(git_repo, "add", LAPTOP)
    (git_repo / "sets/new.toml").write_text('description = "new"\n')
    git(git_repo, "add", "--intent-to-add", "sets/new.toml")
    (git_repo / "sets/stray.toml").write_text("# unknown to git\n")
    (git_repo / "sets/old.toml").unlink()
    before = work(git_repo)
    with graph.base_checkout(git_repo, None) as (tree, info):
        root = tree_of(tree)
        assert info == {"rev": None, "commit": git(git_repo, "rev-parse", "HEAD").strip()}
        for path in (STUDIO, LAPTOP, "sets/new.toml"):
            assert (root / path).read_bytes() == (git_repo / path).read_bytes(), path
        assert "sets/new.toml" in git(root, "ls-files")  # in its index: the flake there sees it
        assert not (root / "sets/stray.toml").exists() and not (root / "sets/old.toml").exists()
    assert work(git_repo) == before and worktrees(git_repo) == 1 and list(tmp_tmpdir.iterdir()) == []
