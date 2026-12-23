"""Edit small TOML spec files in place, keeping comments and layout (docs/SPEC.md §1.5).

Only what spec files use: top-level keys, `[table]` and, for a map slot, `[table.sub]`
(two bare keys), with bare keys inside. A map is written as such a subtable or as an
inline table (`{ key = "value" }`), which `format_value` writes on one line. A list
written one item per line keeps that layout when its items change (`_relist`). Every edit
is checked: the new text is parsed again and must equal the old data with exactly that
change. If it does not (dotted keys, deeper tables, anything this editor does not
understand), the edit is refused instead of written.
"""

from __future__ import annotations

import copy
import json
import re
import tomllib

_HEADER = re.compile(r"^\s*\[\s*([A-Za-z0-9_-]+(?:\s*\.\s*[A-Za-z0-9_-]+)?)\s*\]\s*(#.*)?$")
_ANY_HEADER = re.compile(r"^\s*\[")
_KEY = re.compile(r"^(\s*)([A-Za-z0-9_-]+)(\s*=\s*)(.*)$", re.S)
BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


class TomlEditError(ValueError):
    """The edit cannot be made safely; nothing was changed."""


def _name(raw: str) -> str:
    """A header's table name without spaces: `[ a . b ]` is table "a.b"."""
    return re.sub(r"\s+", "", raw)


def format_key(k: str) -> str:
    """A key as TOML: bare when it can be, else a basic string."""
    return k if BARE_KEY.match(k) else json.dumps(k, ensure_ascii=False)


def format_value(v) -> str:
    if isinstance(v, dict):  # an inline table, on one line (TOML 1.0)
        return "{ " + ", ".join(f"{format_key(k)} = {format_value(x)}" for k, x in v.items()) + " }" if v else "{}"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)  # a JSON string is a valid TOML basic string
    if isinstance(v, list):
        return "[" + ", ".join(format_value(x) for x in v) + "]"
    raise TomlEditError(f"cannot write a {type(v).__name__} value")


def _scan(text: str) -> tuple[int, int | None]:
    """Bracket depth at the end of `text` and where a trailing comment starts (or None)."""
    depth, i, comment = 0, 0, None
    quote = None
    while i < len(text):
        ch = text[i]
        if quote:
            if quote == '"' and ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#":
            comment = i
            break
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        i += 1
    return depth, comment


def _entries(lines: list[str]) -> list[dict]:
    """Key/value entries with their table and line span [start, end)."""
    out, table, i = [], None, 0
    while i < len(lines):
        line = lines[i]
        h = _HEADER.match(line)
        if h:
            table = _name(h.group(1))
            i += 1
            continue
        if _ANY_HEADER.match(line):
            table = ("<other>", i)  # [[array]] or dotted header: never a target
            i += 1
            continue
        m = _KEY.match(line)
        if m:
            depth, _ = _scan(m.group(4))
            end = i + 1
            while depth > 0 and end < len(lines):
                d, _ = _scan(lines[end])
                depth += d
                end += 1
            out.append({"table": table, "key": m.group(2), "start": i, "end": end})
            i = end
            continue
        i += 1
    return out


def _headers(lines: list[str]) -> list[tuple[int, str | None]]:
    out = []
    for i, line in enumerate(lines):
        h = _HEADER.match(line)
        if h:
            out.append((i, _name(h.group(1))))
        elif _ANY_HEADER.match(line) and not _KEY.match(line):
            out.append((i, None))
    return out


def _region(lines: list[str], table: str | None) -> tuple[int, int] | None:
    """[start, end) of the lines that belong to `table` (None: the top level)."""
    heads = _headers(lines)
    if table is None:
        return 0, heads[0][0] if heads else len(lines)
    for n, (i, name) in enumerate(heads):
        if name == table:
            return i + 1, heads[n + 1][0] if n + 1 < len(heads) else len(lines)
    return None


def _table_ok(table: str | None) -> bool:
    return table is None or (len(table.split(".")) <= 2 and all(BARE_KEY.match(p) for p in table.split(".")))


def _apply(text: str, table: str | None, key: str, value, remove: bool) -> str:
    if not BARE_KEY.match(key) or not _table_ok(table):
        raise TomlEditError(f"only bare keys can be edited: {table}.{key}")
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    found = [e for e in _entries(lines) if e["table"] == table and e["key"] == key]
    if len(found) > 1:
        raise TomlEditError(f"{key} appears twice")
    if remove:
        if not found:
            return "".join(lines)
        e = found[0]
        del lines[e["start"]:e["end"]]
        region = _region(lines, table)
        if table is not None and region:
            start, end = region
            body = [l for l in lines[start:end] if l.strip()]
            if not body:  # nothing left in the table: drop its header too
                head = start - 1
                del lines[head:end]
                if head > 0 and not lines[head - 1].strip() and (head >= len(lines) or not lines[head].strip()):
                    del lines[head - 1]
        return "".join(lines)

    new = f"{key} = {format_value(value)}"
    if found:
        e = found[0]
        if isinstance(value, list) and value and e["end"] > e["start"] + 1:
            relaid = _relist(lines[e["start"]:e["end"]], value)
            if relaid is not None:  # a list written one item per line stays so
                lines[e["start"]:e["end"]] = relaid
                return "".join(lines)
        m = _KEY.match(lines[e["start"]])
        indent = m.group(1)
        comment = ""
        if e["end"] == e["start"] + 1:  # one line: keep its trailing comment
            _, at = _scan(m.group(4))
            if at is not None:
                comment = "  " + m.group(4)[at:].rstrip("\n")
        lines[e["start"]:e["end"]] = [f"{indent}{new}{comment}\n"]
        return "".join(lines)

    region = _region(lines, table)
    parent = _region(lines, table.split(".")[0]) if region is None and "." in table else None
    if parent is not None:  # a new [P.S] right after [P]'s own lines, a blank line before
        at = parent[1]
        while at > parent[0] and not lines[at - 1].strip():
            at -= 1
        block = ["\n", f"[{table}]\n", f"{new}\n"]
        if at < len(lines) and lines[at].strip():
            block.append("\n")  # keep a blank line before what follows
        lines[at:at] = block
        return "".join(lines)
    if region is None:  # a new table at the end
        if lines and lines[-1].strip():
            lines.append("\n")
        lines += [f"[{table}]\n", f"{new}\n"]
        return "".join(lines)
    start, end = region
    keys = [e for e in _entries(lines) if e["table"] == table]
    if keys:
        at = max(e["end"] for e in keys)
    else:  # after the region's leading comments, before its trailing blank lines
        at = end
        while at > start and not lines[at - 1].strip():
            at -= 1
    lines.insert(at, f"{new}\n")
    if table is None and at + 1 < len(lines) and _ANY_HEADER.match(lines[at + 1]):
        lines.insert(at + 1, "\n")  # keep a blank line before the first table
    return "".join(lines)


_OPEN = re.compile(r"^\[\s*(#.*)?$", re.S)
_CLOSE = re.compile(r"^\s*\]\s*(#.*)?$", re.S)
_ITEM = re.compile(r"^(\s*)(.*?)(\s*,)?(\s*)$", re.S)


def _same(a, b) -> bool:
    """Equal as TOML values: `1` and `true` differ."""
    return type(a) is type(b) and a == b


def _relist(entry: list[str], value: list) -> list[str] | None:
    """The lines of a list written one item per line (`key = [`, an item a line, each
    with its own comment, `]`) holding `value` instead: the lines of the items it keeps,
    in their order, unchanged but for the comma; the lines of the items it drops
    removed; new items added after the last item, in the list's indentation; the old
    last item's trailing comma (or its absence) kept for the new last one. Comment and
    blank lines stay. None when the entry has another shape (the caller writes the
    list on one line)."""
    m = _KEY.match(entry[0])
    if not m or not _OPEN.match(m.group(4).rstrip("\n")) or not _CLOSE.match(entry[-1].rstrip("\n")):
        return None
    middle, items = [], []  # middle: (line, item or None)
    for line in entry[1:-1]:
        text = line.rstrip("\n")
        if not text.strip() or text.lstrip().startswith("#"):
            middle.append((line, None))
            continue
        depth, at = _scan(text)
        code, comment = (text, "") if at is None else (text[:at], text[at:])
        lead, literal, comma, gap = _ITEM.match(code).groups()
        if depth != 0 or not literal:
            return None
        try:
            parsed = tomllib.loads(f"v = {literal}")["v"]
        except tomllib.TOMLDecodeError:
            return None  # several items on a line, or a value split over lines
        if isinstance(parsed, (list, dict)):
            return None
        item = {"lead": lead, "literal": literal, "comma": bool(comma), "gap": gap, "comment": comment, "value": parsed}
        middle.append((line, item))
        items.append(item)
    trailing = items[-1]["comma"] if items else True
    indent = items[0]["lead"] if items else m.group(1) + "    "
    # Keep the old items that start `value`, in order; the rest of `value` is new.
    j, kept = 0, []
    for item in items:
        if j < len(value) and _same(item["value"], value[j]):
            kept.append(item)
            j += 1
    if not kept and items:
        return None  # nothing of the old list stays: write it anew
    fresh = [{"lead": indent, "literal": format_value(x), "comma": True, "gap": "", "comment": ""} for x in value[j:]]
    last = max((n for n, (_, it) in enumerate(middle) if it is not None), default=-1)
    rows = []
    for n, (line, it) in enumerate(middle):
        if it is None or any(it is k for k in kept):
            rows.append((line, it))
        if n == last:
            rows += [(None, f) for f in fresh]
    if last < 0:
        rows += [(None, f) for f in fresh]
    order = [it for _, it in rows if it is not None]
    out = [entry[0]]
    for line, it in rows:
        if it is None:
            out.append(line)
            continue
        comma = trailing if it is order[-1] else True
        if line is not None and comma == it["comma"]:
            out.append(line)
        else:
            out.append(f"{it['lead']}{it['literal']}{',' if comma else ''}{it['gap']}{it['comment']}\n")
    out.append(entry[-1] if entry[-1].endswith("\n") else entry[-1] + "\n")
    return out


def _expected(data: dict, table: str | None, key: str, value, remove: bool) -> dict:
    want = copy.deepcopy(data)
    target = want
    for part in ([] if table is None else table.split(".")):
        target = target.setdefault(part, {})
        if not isinstance(target, dict):
            raise TomlEditError(f"{table} is not a table")
    if remove:
        target.pop(key, None)
    else:
        target[key] = value
    return _norm(want)


def _norm(data: dict) -> dict:
    """An empty table means the same with or without its header, at any depth."""
    out = {}
    for k, v in data.items():
        if isinstance(v, dict):
            v = _norm(v)
            if not v:
                continue
        out[k] = v
    return out


def edit(text: str, table: str | None, key: str, value=None, *, remove: bool = False) -> str:
    """Set (or remove) `table.key` in `text`. Refuses (TomlEditError) unless the result
    parses to exactly the old data with that one change."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise TomlEditError(f"the file is not valid TOML: {e}") from e
    new = _apply(text, table, key, value, remove)
    try:
        got = tomllib.loads(new)
    except tomllib.TOMLDecodeError as e:
        raise TomlEditError(f"the edit would break the file: {e}") from e
    if _norm(got) != _expected(data, table, key, value, remove):
        raise TomlEditError("the file uses a layout this editor does not change safely")
    return new


def tables(text: str) -> set[str]:
    """The `[table]` and `[table.sub]` headers a text has, by name."""
    return {name for _, name in _headers(text.splitlines()) if name is not None}


def has_key(text: str, table: str | None, key: str) -> bool:
    """Is `key` written in `table` as a line of its own (`key = …`)?"""
    return any(e["table"] == table and e["key"] == key for e in _entries(text.splitlines(keepends=True)))


def drop_table(text: str, name: str) -> str:
    """Remove the table `[name]` with its lines (up to the next header), checked like an
    edit: the result must be the old data without that table."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise TomlEditError(f"the file is not valid TOML: {e}") from e
    lines = text.splitlines(keepends=True)
    heads = _headers(lines)
    for n, (i, h) in enumerate(heads):
        if h == name:
            end = heads[n + 1][0] if n + 1 < len(heads) else len(lines)
            del lines[i:end]
            if i > 0 and not lines[i - 1].strip() and (i >= len(lines) or not lines[i].strip()):
                del lines[i - 1]
            break
    new = "".join(lines)
    want = copy.deepcopy(data)
    *parents, last = name.split(".")
    target = want
    for part in parents:
        target = target.get(part) if isinstance(target, dict) else None
    if isinstance(target, dict):
        target.pop(last, None)
    try:
        got = tomllib.loads(new)
    except tomllib.TOMLDecodeError as e:
        raise TomlEditError(f"the edit would break the file: {e}") from e
    if _norm(got) != _norm(want):
        raise TomlEditError("the file uses a layout this editor does not change safely")
    return new


def parse_value(raw: str):
    """A TOML literal (true, 3, "x", [..]); anything else is taken as a plain string."""
    try:
        return tomllib.loads(f"v = {raw}")["v"]
    except tomllib.TOMLDecodeError:
        return raw
