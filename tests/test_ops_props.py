"""Properties of commutation (SPEC §1.6) over random ops on small spec files, applied
with the CLI's own TOML edits (ops.apply → tomledit).

- Ops that pairwise do not clash give, in any order, files with the same data; the text
  is byte-identical too unless two of them add or drop a key, a table or a list item
  in the same file (where a new line lands follows the order).
- `same` ops: after one, the other is `already` and changes nothing.
- `commutes` is symmetric.
Seeds are fixed, so a failure is reproducible; the failing case is in the message.
"""

import itertools
import random
import tomllib

import pytest

from ariadne import ops

FILES = {
    "hosts/h/host.toml": (
        "# a host\n"
        'users = ["u"]\n'
        'use = ["s1", "x"]  # what it uses\n'
        'off = ["y"]\n'
        "\n"
        "[p]\n"
        "a = 1  # a scalar\n"
        'l = ["one", "two"]\n'
        "\n"
        "[q]\n"
        'm = ["k"]\n'
    ),
    "sets/s.toml": 'description = "a set"\nuse = ["x"]\n\n[p]\nl = []\n',
    "users/u/user.toml": '# only lists\n[q]\nm = ["k", "j"]\n',
    "users/u/on/h.toml": None,  # not there yet
}
TARGETS = ["host:h", "set:s", "user:u", "user:u@h"]
SCALARS, LISTS = ["p.a", "r.b"], ["p.l", "q.m", "r.n"]
ITEMS, NODES = ["one", "two", "k", "j", "new"], ["x", "y", "z", "s1"]
SCALAR_VALUES, LIST_VALUES = ["1", "2", '"z"', "true"], ['["one"]', "[]", '["k", "new"]']


def random_op(rnd):
    target = rnd.choice(TARGETS)
    name = rnd.choice(["set", "unset", "add", "remove", "attach", "detach", "off", "on"])
    if name in ("attach", "detach", "off", "on"):
        return ops.canonical(name, target, [rnd.choice(NODES)])
    if name in ("add", "remove"):
        return ops.canonical(name, target, [rnd.choice(LISTS), rnd.choice(ITEMS)])
    slot = rnd.choice(SCALARS + LISTS)
    if name == "unset":
        return ops.canonical(name, target, [slot])
    return ops.canonical(name, target, [slot, rnd.choice(SCALAR_VALUES if slot in SCALARS else LIST_VALUES)])


def non_clashing(rnd, n):
    chosen = []
    for _ in range(n * 4):
        o = random_op(rnd)
        if all(ops.commutes(o, c) != "clash" for c in chosen):
            chosen.append(o)
        if len(chosen) == n:
            break
    return chosen


def data(texts):
    return {p: (None if v is None else tomllib.loads(v)) for p, v in texts.items()}


def sort_lists(d, keys):
    """Sort the lists at (file, key) in `keys`: several insertions land in order."""
    out = {}
    for path, doc in d.items():
        if doc is None:
            out[path] = None
            continue
        doc = {k: (dict(v) if isinstance(v, dict) else v) for k, v in doc.items()}
        for p, k in keys:
            if p != path:
                continue
            if "." in k:
                prim, _, slot = k.partition(".")
                if isinstance(doc.get(prim), dict) and isinstance(doc[prim].get(slot), list):
                    doc[prim][slot] = sorted(doc[prim][slot])
            elif isinstance(doc.get(k), list):
                doc[k] = sorted(doc[k])
        out[path] = doc
    return out


def shape(text):
    """The keys and tables a text has (what moves a line when added or dropped)."""
    if text is None:
        return None
    d = tomllib.loads(text)
    return {(k, tuple(sorted(v)) if isinstance(v, dict) else None) for k, v in d.items()}


def growing(op, before, after):
    """Does this op add or drop a key, a table or a list item (where it lands follows the order)?"""
    path = ops.target_file(op["target"])
    return op["op"] in ("add", "attach", "off") or shape(before.get(path)) != shape(after.get(path))


@pytest.mark.parametrize("seed", range(40))
def test_non_clashing_ops_commute(seed):
    rnd = random.Random(seed)
    for _ in range(25):
        seq = non_clashing(rnd, rnd.randint(2, 6))
        first, _ = ops.apply_all(FILES, seq)
        # what grows, per file, in the first order
        grows, texts = {}, dict(FILES)
        for o in seq:
            after, _ = ops.apply_all(texts, [o])
            if growing(o, texts, after):
                grows[ops.target_file(o["target"])] = grows.get(ops.target_file(o["target"]), 0) + 1
            texts = after
        inserted = [ops.key(o) for o in seq if o["op"] in ("add", "attach", "off")]
        many = {k for k in inserted if inserted.count(k) > 1}
        perms = list(itertools.permutations(seq)) if len(seq) <= 4 else [rnd.sample(seq, len(seq)) for _ in range(12)]
        for perm in perms:
            got, _ = ops.apply_all(FILES, list(perm))
            assert sort_lists(data(got), many) == sort_lists(data(first), many), (seed, seq, perm)
            for path in FILES:
                if grows.get(path, 0) <= 1:
                    assert got[path] == first[path], (seed, path, seq, perm)


@pytest.mark.parametrize("seed", range(20))
def test_same_ops_have_one_effect(seed):
    rnd = random.Random(1000 + seed)
    found = 0
    for _ in range(400):
        a = random_op(rnd)
        b = dict(a) if rnd.random() < 0.3 else random_op(rnd)
        if ops.commutes(a, b) != "same":
            continue
        found += 1
        once, _ = ops.apply_all(FILES, [a])
        twice, statuses = ops.apply_all(FILES, [a, b])
        assert twice == once and statuses[1] == "already", (a, b)
    assert found


def test_commutes_is_symmetric_and_independent_of_spelling():
    rnd = random.Random(5)
    for _ in range(3000):
        a, b = random_op(rnd), random_op(rnd)
        assert ops.commutes(a, b) == ops.commutes(b, a)
        assert ops.commutes(a, a) == "same"
        assert ops.commutes(ops.from_json(a), ops.from_json(b)) == ops.commutes(a, b)


def test_clashes_are_real_somewhere():
    """Each kind of clash in the table has a case where the order changes the files."""
    rnd = random.Random(11)
    kinds = set()
    for _ in range(4000):
        a, b = random_op(rnd), random_op(rnd)
        if ops.commutes(a, b) != "clash":
            continue
        ab, _ = ops.apply_all(FILES, [a, b])
        ba, _ = ops.apply_all(FILES, [b, a])
        if data(ab) != data(ba):
            kinds.add(tuple(sorted((a["op"], b["op"]))))
    assert {("add", "remove"), ("attach", "detach"), ("off", "on"), ("set", "set"),
            ("set", "unset"), ("add", "set")} <= kinds


def test_independent_ops_keep_their_status_in_either_order():
    rnd = random.Random(23)
    found = 0
    for _ in range(4000):
        a, b = random_op(rnd), random_op(rnd)
        if ops.commutes(a, b) != "independent":
            continue
        found += 1
        _, ab = ops.apply_all(FILES, [a, b])
        _, ba = ops.apply_all(FILES, [b, a])
        assert ab == ba[::-1], (a, b)
    assert found > 1000
