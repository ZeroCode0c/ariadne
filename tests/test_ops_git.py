"""`ariadne ops REV` and `ops REV1..REV2` (SPEC §1.6): the ops in each commit's trailers
and whether replaying them on the parent's files reproduces the commit. Real Git repos
in a temporary directory; nothing is evaluated.
"""

import io
import json
import subprocess

import pytest

from ariadne import ops
from test_graph_cli import as_json, ariadne, repo  # noqa: F401  (repo is a fixture)

pytestmark = pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True).returncode != 0,
                                reason="git is not on PATH")

HOST = 'users = ["u"]\nuse = ["x"]\n\n[p]\nl = ["a"]  # kept\n'
SET = 'description = "a set"\n'


def git(root, *argv):
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                           "-c", "commit.gpgsign=false", *argv], check=True, capture_output=True, text=True).stdout


def write(root, path, text):
    f = root / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)


def commit(root, subject, ops_=(), extra=""):
    git(root, "add", "-A")
    body = "\n".join(ops.trailer(o) for o in ops_)
    msg = subject + ("\n\nSome words about it.\n\n" + body if body else "") + extra
    git(root, "commit", "-q", "--allow-empty", "-m", msg)
    return git(root, "rev-parse", "HEAD").strip()


def by_ops(root, subject, *ops_):
    """Make a commit the way nixctl would: apply the ops with ariadne's own edits."""
    paths = sorted({ops.target_file(o["target"]) for o in ops_})
    before = {p: ((root / p).read_text() if (root / p).exists() else None) for p in paths}
    after, _ = ops.apply_all(before, list(ops_))
    for p, text in after.items():
        if text is not None:
            write(root, p, text)
    return commit(root, subject, ops_)


@pytest.fixture
def flake(tmp_path):
    root = tmp_path / "flake"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    write(root, "flake.nix", "{ outputs = _: { }; }\n")
    write(root, "hosts/h/host.toml", HOST)
    write(root, "sets/s.toml", SET)
    commit(root, "init")
    return root


def log(root, rev):
    return ops.log(root, rev)


def only(root, rev):
    doc = log(root, rev)
    assert len(doc["commits"]) == 1, doc
    return doc["commits"][0]


A = ops.canonical("add", "host:h", ["p.l", "b"])
B = ops.canonical("attach", "set:s", ["x"])
C = ops.canonical("set", "user:u@h", ["p.a", "true"])


def test_a_commit_made_by_its_ops_is_not_manual(flake):
    sha = by_ops(flake, "edit", A, B, C)
    c = only(flake, sha)
    assert c["ops"] == [A, B, C] and c["manual"] is False and c["merge"] is False
    assert c["files"] == ["hosts/h/host.toml", "sets/s.toml", "users/u/on/h.toml"]
    assert c["differs"] == [] and c["invalid"] == [] and c["replay_error"] is None
    assert c["subject"] == "edit" and len(c["parents"]) == 1


def test_a_hand_edit_next_to_the_ops_is_manual(flake):
    write(flake, "sets/s.toml", SET + "# by hand\n")
    sha = by_ops(flake, "edit", A)
    c = only(flake, sha)
    assert c["manual"] is True and c["differs"] == ["sets/s.toml"]


def test_spec_changes_without_trailers_are_manual(flake):
    write(flake, "hosts/h/host.toml", HOST.replace('"a"', '"a", "b"'))
    c = only(flake, commit(flake, "by hand"))
    assert (c["ops"], c["manual"], c["differs"]) == ([], True, ["hosts/h/host.toml"])


def test_ops_that_are_not_in_the_commit_are_manual(flake):
    c = only(flake, commit(flake, "claims", [A]))  # trailers, but no change
    assert c["manual"] is True and c["files"] == [] and c["differs"] == ["hosts/h/host.toml"]


def test_commits_without_spec_changes_or_trailers_are_skipped(flake):
    base = git(flake, "rev-parse", "HEAD").strip()
    write(flake, "hosts/h/hardware.nix", "{ }\n")  # under hosts/, not a spec file
    write(flake, "README.md", "x\n")
    commit(flake, "not spec")
    sha = by_ops(flake, "edit", A)
    doc = log(flake, f"{base}..HEAD")
    assert [c["commit"] for c in doc["commits"]] == [sha] and doc["skipped"] == 1
    assert log(flake, "HEAD~1") == {"schema": 2, "op": "ops", "version": 1, "rev": "HEAD~1", "commits": [], "skipped": 1}


def test_a_range_is_oldest_first(flake):
    base = git(flake, "rev-parse", "HEAD").strip()
    one = by_ops(flake, "one", A)
    two = by_ops(flake, "two", B)
    three = by_ops(flake, "three", ops.canonical("remove", "host:h", ["p.l", "b"]))
    doc = log(flake, f"{base}..{three}")
    assert [c["commit"] for c in doc["commits"]] == [one, two, three]
    assert all(c["manual"] is False for c in doc["commits"])


def test_unreadable_trailers_are_listed_and_make_the_commit_manual(flake):
    sha = commit(flake, "bad", extra="\n\nAriadne-Op: {nope\nAriadne-Op: " + json.dumps({**A, "v": 2}) + "\n")
    c = only(flake, sha)
    assert [i["code"] for i in c["invalid"]] == ["ops_invalid", "ops_version"] and c["manual"] is True


def test_an_op_that_cannot_apply_is_a_replay_error(flake):
    write(flake, "hosts/h/host.toml", HOST.replace('l = ["a"]', "l = 3"))
    commit(flake, "scalar")
    write(flake, "hosts/h/host.toml", HOST)
    c = only(flake, commit(flake, "claims", [A]))
    assert c["replay_error"]["code"] == "ops_not_a_list" and c["replay_error"]["index"] == 0 and c["manual"] is True


def test_the_root_commit_starts_from_no_files(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    write(root, "flake.nix", "{ }\n")
    sha = by_ops(root, "first", B)
    c = only(root, sha)
    assert c["parents"] == [] and c["manual"] is False and c["files"] == ["sets/s.toml"]


def test_merges_are_listed_but_not_judged(flake):
    git(flake, "checkout", "-q", "-b", "side")
    by_ops(flake, "side", B)
    git(flake, "checkout", "-q", "main")
    by_ops(flake, "main", A)
    git(flake, "merge", "-q", "--no-edit", "side")
    c = only(flake, "HEAD")
    assert c["merge"] is True and c["manual"] is None and len(c["parents"]) == 2 and c["files"] == ["sets/s.toml"]


def test_a_flake_in_a_subdirectory(tmp_path):
    top = tmp_path / "top"
    top.mkdir()
    git(top, "init", "-q", "-b", "main")
    flake = top / "nix"
    write(flake, "flake.nix", "{ }\n")
    write(flake, "hosts/h/host.toml", HOST)
    write(top, "hosts/h/host.toml", "outside the flake\n")
    commit(top, "init")
    sha = by_ops(flake, "edit", A)
    assert only(flake, sha)["manual"] is False


def test_git_errors(flake, tmp_path):
    with pytest.raises(ops.AriadneError) as e:
        log(flake, "no-such-rev")
    assert e.value.code == "ops_bad_revision"
    with pytest.raises(ops.AriadneError) as e:
        log(flake, "no-such..HEAD")
    assert e.value.code == "ops_bad_revision"
    lone = tmp_path / "lone"
    lone.mkdir()
    with pytest.raises(ops.AriadneError) as e:
        log(lone, "HEAD")
    assert e.value.code == "ops_not_a_repo"


def test_the_command_line(flake):
    by_ops(flake, "edit", A)
    code, doc = as_json("--flake", str(flake), "ops", "HEAD")
    assert code == 0 and doc["commits"][0]["ops"] == [A]
    code, out = ariadne("--flake", str(flake), "ops", "HEAD")
    assert code == 0 and "  add host:h p.l b\n" in out and "[reproduced by its ops]" in out
    code, doc = as_json("--flake", str(flake), "ops", "nope")
    assert code == 2 and doc["error"]["code"] == "ops_bad_revision"


# --- end to end: what `spec batch --yes` writes is reproduced by its `ops` ---------

def test_spec_batch_then_commit_with_its_ops_is_not_manual(repo, monkeypatch):  # noqa: F811
    git(repo, "init", "-q", "-b", "main")
    write(repo, "flake.nix", "{ }\n")
    commit(repo, "init")
    edits = [{"op": "add", "target": "set:studio", "args": ["engine.extra", "krita"]},
             {"op": "set", "target": "user:alice@laptop", "args": ["tui.theme", "dark"]},
             {"op": "off", "target": "user:alice", "args": ["tui/aliases"]},
             {"op": "detach", "target": "host:desktop", "args": ["studio"]}]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(edits)))
    code, doc = as_json("spec", "batch", "--yes")
    assert code == 0 and doc["written"], doc
    sha = commit(repo, "batch", doc["ops"])
    c = only(repo, sha)
    assert c["manual"] is False and c["ops"] == doc["ops"]
    assert c["files"] == sorted(f["file"] for f in doc["files"])
