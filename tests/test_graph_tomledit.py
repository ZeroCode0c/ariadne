"""ariadne.tomledit (SPEC §1.5): edits keep comments and change exactly one thing.

The property test is stateful: a model dict, random operations (seeded, so CI is
deterministic) and, after every step, the file must parse to the model, keep every
comment it had and end with a newline.
"""

import random
import tomllib

import pytest

from ariadne import tomledit
from ariadne.tomledit import TomlEditError, edit, parse_value

BASE = """\
# Spec for this machine.
# Second comment line.
users = ["alice"]

[engine]
# Does the engine run here?
enable = true  # yes

[packages]
user = [
  "git",  # a comment inside the list
  "gimp",
]
"""


def test_replace_keeps_the_trailing_comment():
    out = edit(BASE, "engine", "enable", False)
    assert "enable = false  # yes\n" in out
    assert out.replace("enable = false  # yes", "enable = true  # yes") == BASE


def test_insert_into_an_existing_table_goes_after_its_keys():
    out = edit(BASE, "engine", "access", True)
    assert "enable = true  # yes\naccess = true\n" in out


def test_new_table_at_the_end():
    out = edit(BASE, "editor", "lang", "es")
    assert out.endswith('\n\n[editor]\nlang = "es"\n')


def test_new_top_level_key_stays_above_the_first_table():
    out = edit('# only a comment\n\n[engine]\nenable = true\n', None, "sets", ["studio"])
    assert out == '# only a comment\nsets = ["studio"]\n\n[engine]\nenable = true\n'


def test_new_top_level_key_before_a_table_at_the_very_top_leaves_a_blank_line():
    out = edit("[engine]\nenable = true\n", None, "sets", ["studio"])
    assert out == 'sets = ["studio"]\n\n[engine]\nenable = true\n'


def test_a_header_inside_a_multi_line_string_is_not_mistaken_for_a_table():
    # The editor's line scan sees `[engine]` here; only the final check notices that
    # writing "inside" it would change the string instead of adding a key.
    text = 'note = """\n[engine]\n"""\n'
    with pytest.raises(TomlEditError):
        edit(text, "engine", "enable", True)


def test_new_top_level_key_after_existing_ones():
    out = edit(BASE, None, "sets", ["studio"])
    assert 'users = ["alice"]\nsets = ["studio"]\n' in out


# --- a list written one item per line keeps that layout ------------------------------

LIST = 'users = ["alice"]\nuse = [\n  "studio",  # the studio\n  # tools\n  "base",\n  "net",\n]\noff = ["x"]\n'


@pytest.mark.parametrize("value, want", [
    (["studio", "base", "net", "games"], LIST.replace('  "net",\n', '  "net",\n  "games",\n')),  # attach: a line at the end
    (["studio", "net"], LIST.replace('  "base",\n', "")),  # detach: its line goes, comments stay
    (["base", "net"], LIST.replace('  "studio",  # the studio\n', "")),
    (["studio", "base", "net"], LIST),
    (["net", "base"], LIST.replace('  "studio",  # the studio\n', "").replace('  "base",\n  "net",\n', '  "net",\n  "base",\n')),
])
def test_a_multi_line_list_keeps_its_layout(value, want):
    out = edit(LIST, None, "use", value)
    assert out == want and tomllib.loads(out)["use"] == value


def test_the_trailing_comma_style_is_kept():
    text = 'use = [\n    "a",\n    "b"\n]\n'
    assert edit(text, None, "use", ["a", "b", "c"]) == 'use = [\n    "a",\n    "b",\n    "c"\n]\n'
    assert edit(text, None, "use", ["a"]) == 'use = [\n    "a"\n]\n'
    assert edit('use = [ # mine\n]\n', None, "use", ["x"]) == 'use = [ # mine\n    "x",\n]\n'


def test_the_kept_item_of_a_multi_line_list_keeps_its_comment():
    out = edit(BASE, "packages", "user", ["git"])
    assert '[packages]\nuser = [\n  "git",  # a comment inside the list\n]\n' in out and "gimp" not in out


@pytest.mark.parametrize("text, key, value, want", [
    (LIST, "use", [], 'use = []\n'),  # emptied
    (LIST, "use", ["other"], 'use = ["other"]\n'),  # nothing of it stays: a new value
    ('use = ["a",\n  "b"]\n', "use", ["a", "b", "c"], 'use = ["a", "b", "c"]\n'),  # an item on the opening line
    ('use = [\n  "a", "b",\n]\n', "use", ["a", "b", "c"], 'use = ["a", "b", "c"]\n'),  # two items on a line
    ('v = [\n  [1, 2],\n]\n', "v", [[1, 2], [3]], 'v = [[1, 2], [3]]\n'),  # lists in a list
])
def test_other_shapes_are_written_on_one_line(text, key, value, want):
    out = edit(text, None, key, value)
    assert want in out and tomllib.loads(out)[key] == value


@pytest.mark.parametrize("seed", range(60))
def test_random_item_edits_keep_a_multi_line_list(seed):
    """Appending and removing items (what attach/detach and add/remove do): the data is
    the model's, the list stays one item per line, and an item that stays keeps its line
    (comment included) but for its comma."""
    rnd = random.Random(seed)
    start = ["a", "b", "c", 1, True]
    text = 'x = 1\nl = [\n  # first\n' + "".join(f'  {tomledit.format_value(v)},  # c{i}\n' for i, v in enumerate(start)) + ']\n'
    model, comment = list(start), {repr(v): f"# c{i}" for i, v in enumerate(start)}
    pool = ["d", "e", "f # g", 'q"uote', 7, False, "a"]
    for _ in range(12):
        if model and rnd.random() < 0.5:
            gone = model.pop(rnd.randrange(len(model)))  # by place: 1 == True in Python
            comment.pop(repr(gone), None)  # back later, it is a new line
        else:
            v = rnd.choice(pool)
            if any(type(v) is type(m) and v == m for m in model):
                continue
            model.append(v)
        text = edit(text, None, "l", list(model))
        assert tomllib.loads(text)["l"] == model, (seed, text)
        lines = text.splitlines()
        if model:
            assert "l = [" in lines and "]" in lines and "  # first" in lines, text
            body = lines[lines.index("l = [") + 1:lines.index("]")]
            items = [line for line in body if not line.lstrip().startswith("#")]
            assert len(items) == len(model), text
            for line, v in zip(items, model):
                assert line.startswith("  " + tomledit.format_value(v)), (line, v)
                if repr(v) in comment:
                    assert line.endswith(comment[repr(v)]), (line, v)
        else:
            assert "l = []" in lines
            break


def test_removing_the_last_key_drops_an_empty_table():
    out = edit("a = 1\n\n[t]\nk = 2\n", "t", "k", remove=True)
    assert out == "a = 1\n"


def test_removing_keeps_a_table_with_comments():
    out = edit("[t]\n# keep me\nk = 2\n", "t", "k", remove=True)
    assert out == "[t]\n# keep me\n"


def test_removing_a_missing_key_changes_nothing():
    assert edit(BASE, "engine", "nope", remove=True) == BASE


def test_strings_with_hash_and_brackets():
    text = 'name = "a # not a comment ]"  # real\n'
    out = edit(text, None, "name", "b")
    assert out == 'name = "b"  # real\n'


def test_setting_the_same_value_twice_is_idempotent():
    once = edit(BASE, "engine", "access", True)
    assert edit(once, "engine", "access", True) == once


def test_dotted_keys_are_refused_not_mangled():
    with pytest.raises(TomlEditError):
        edit("engine.enable = true\n", "engine", "access", True)


def test_invalid_toml_is_refused():
    with pytest.raises(TomlEditError):
        edit("a = [\n", None, "b", 1)


def test_non_bare_keys_are_refused():
    with pytest.raises(TomlEditError):
        edit("", "t", "a key", 1)


def test_file_without_final_newline():
    assert edit("a = 1", None, "b", 2) == "a = 1\nb = 2\n"


def test_empty_file():
    assert edit("", "t", "k", 1) == "[t]\nk = 1\n"


@pytest.mark.parametrize("raw,want", [
    ("true", True), ("false", False), ("3", 3), ('"x y"', "x y"), ('["a", "b"]', ["a", "b"]),
    ("plain words", "plain words"), ("gimp", "gimp"),
])
def test_parse_value(raw, want):
    assert parse_value(raw) == want


# --- stateful property -------------------------------------------------------------

TABLES = [None, "engine", "packages", "editor"]
KEYS = ["enable", "access", "user", "system", "lang"]


def random_value(rnd):
    return rnd.choice([
        True, False, 0, -7, 42, "", "x", 'quote " inside', "hash # inside", "bracket ] inside", "ñandú",
        [], ["a"], ["a", "b # c", "d]"],
    ])


def normalize(data):
    return {k: v for k, v in data.items() if not (isinstance(v, dict) and not v)}


@pytest.mark.parametrize("seed", range(150))
def test_random_edits_match_a_model(seed):
    rnd = random.Random(seed)
    text = BASE
    model = tomllib.loads(BASE)
    comments = [line for line in BASE.splitlines() if line.lstrip().startswith("#")]
    for _ in range(25):
        table, key = rnd.choice(TABLES), rnd.choice(KEYS)
        if table is None and key in ("engine", "packages", "editor"):
            continue
        target = model if table is None else model.setdefault(table, {})
        if table is None and isinstance(model.get(key), dict):
            continue  # a top-level key named like a table: not something spec files do
        if rnd.random() < 0.3:
            text = edit(text, table, key, remove=True)
            target.pop(key, None)
        else:
            value = random_value(rnd)
            text = edit(text, table, key, value)
            target[key] = value
        assert normalize(tomllib.loads(text)) == normalize(model), (seed, text)
        assert text.endswith("\n")
        for c in comments:
            if "inside the list" in c or "Does the engine" in c:
                continue  # these belong to values/tables that may be replaced or removed
            assert c in text, (seed, c, text)
    assert tomledit.edit(text, None, "users", model.get("users", ["alice"])) is not None
