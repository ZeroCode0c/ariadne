r"""Message catalogs: ariadne/i18n/<code>/<area>.json, merged per language.

One file per area (graph.json for the CLI, compiler.json for the Nix compiler, core.json
for the rest); keys are namespaced "<area>.<key>". English is the base and the fallback
for any missing key. The Nix compiler reads compiler.json itself.

Which language (first match wins):
  1. --lang CODE / ARIADNE_LANG
  2. the system's  LC_ALL, LC_MESSAGES, LANG
  3. English

Machine-readable fields (`code`) are always English.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

I18N_DIR = Path(__file__).resolve().parent / "i18n"
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_cache: dict[str, dict] = {}
_lang: str | None = None


def available() -> list[str]:
    return sorted(p.name for p in I18N_DIR.iterdir() if p.is_dir())


def match(tag: str | None) -> str | None:
    if not tag or not isinstance(tag, str):
        return None
    tag = tag.split(".")[0].replace("_", "-").strip().lower()
    avail = available()
    for cand in (tag, tag.split("-")[0]):
        if cand in avail:
            return cand
    return None


def system_lang() -> str | None:
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(name)
        if value:  # the first non-empty one decides, as in POSIX
            return match(value)
    return None


def resolve() -> tuple[str, str]:
    """(code, origin) with origin env | system | default."""
    for code, origin in ((match(os.environ.get("ARIADNE_LANG")), "env"),
                         (system_lang(), "system")):
        if code:
            return code, origin
    return "en", "default"


def detect() -> str:
    return resolve()[0]


def set_lang(code: str | None) -> None:
    global _lang
    _lang = match(code) if code else None


def current() -> str:
    return _lang or detect()


def catalog(code: str) -> dict:
    if code not in _cache:
        merged: dict = {}
        for f in sorted((I18N_DIR / code).glob("*.json")):
            data = json.loads(f.read_text(encoding="utf-8"))
            merged.update({k: v for k, v in data.items() if k != "_meta"})
        _cache[code] = merged
    return _cache[code]


def _pick(value, vars):
    if isinstance(value, dict):  # plural {"one": …, "other": …}
        n = vars.get("n", vars.get("count"))
        value = value.get("one") if n == 1 and "one" in value else value.get("other", "")
    return value


def t(key: str, **vars) -> str:
    text = catalog(current()).get(key)
    if text is None:
        text = catalog("en").get(key, key)
    text = _pick(text, vars)
    return _PLACEHOLDER.sub(lambda m: str(vars.get(m.group(1), m.group(0))), text)
