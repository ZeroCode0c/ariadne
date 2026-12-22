"""A tiny JSON Schema (2020-12) validator for the subset docs/graph.schema.json uses.

Zero dependencies on purpose (the project has none). Keywords: type, enum, const,
properties, required, additionalProperties, items, anyOf, minimum, $ref (to
#/$defs/...). Annotations ($schema, $id, title, description, $defs) are ignored. Any
other keyword is an error, so the schema cannot drift outside what is checked here.
"""
from __future__ import annotations

KEYWORDS = {"type", "enum", "const", "properties", "required", "additionalProperties", "items", "anyOf", "minimum", "$ref"}
ANNOTATIONS = {"$schema", "$id", "title", "description", "$defs"}
TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def _same(a, b) -> bool:
    """JSON equality: 1 and true differ."""
    return type(a) is type(b) and a == b if isinstance(a, bool) or isinstance(b, bool) else a == b


def errors(value, schema: dict, root: dict | None = None, at: str = "$") -> list[str]:
    """Every place where `value` breaks `schema`, as `path: reason`. [] means valid."""
    root = schema if root is None else root
    unknown = set(schema) - KEYWORDS - ANNOTATIONS
    if unknown:
        raise ValueError(f"{at}: schema keyword(s) not supported: {sorted(unknown)}")
    out: list[str] = []
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/$defs/"):
            raise ValueError(f"{at}: only #/$defs/ references are supported ({ref})")
        out += errors(value, root["$defs"][ref[len("#/$defs/"):]], root, at)
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(TYPES[t](value) for t in types):
            return out + [f"{at}: expected {' or '.join(types)}, got {type(value).__name__}"]
    if "const" in schema and not _same(value, schema["const"]):
        out.append(f"{at}: expected {schema['const']!r}, got {value!r}")
    if "enum" in schema and not any(_same(value, e) for e in schema["enum"]):
        out.append(f"{at}: {value!r} not one of {schema['enum']!r}")
    if "minimum" in schema and TYPES["number"](value) and value < schema["minimum"]:
        out.append(f"{at}: {value} < {schema['minimum']}")
    if "anyOf" in schema:
        tries = [errors(value, s, root, at) for s in schema["anyOf"]]
        if all(tries):
            out.append(f"{at}: matches none of anyOf ({'; '.join(min(tries, key=len))})")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                out.append(f"{at}: missing {key!r}")
        extra = schema.get("additionalProperties", True)
        for key, v in value.items():
            if key in props:
                out += errors(v, props[key], root, f"{at}.{key}")
            elif extra is False:
                out.append(f"{at}: unexpected key {key!r}")
            elif isinstance(extra, dict):
                out += errors(v, extra, root, f"{at}.{key}")
    if isinstance(value, list) and "items" in schema:
        for i, v in enumerate(value):
            out += errors(v, schema["items"], root, f"{at}[{i}]")
    return out
