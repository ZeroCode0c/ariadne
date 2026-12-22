"""Catalogs (ariadne/i18n/<lang>/*.json) and language selection."""

import re
from pathlib import Path

from ariadne import i18n

LIB = Path(i18n.__file__).resolve().parent
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def forms(value):
    return list(value.values()) if isinstance(value, dict) else [value]


def test_catalogs_have_the_same_keys_and_placeholders():
    en = i18n.catalog("en")
    for code in i18n.available():
        cat = i18n.catalog(code)
        assert set(cat) == set(en), f"{code}: keys differ from en"
        for key, value in cat.items():
            for form in forms(value):
                assert form.strip(), f"{code}: {key} is empty"
            got = {p for f in forms(value) for p in PLACEHOLDER.findall(f)}
            want = {p for f in forms(en[key]) for p in PLACEHOLDER.findall(f)}
            assert got == want, f"{code}: {key} placeholders {got} != {want}"


def test_every_literal_key_in_the_code_exists():
    en = i18n.catalog("en")
    used = set()
    for py in LIB.glob("*.py"):
        used |= set(re.findall(r"""\bt\(\s*["']([a-z_]+\.[\w.\-]+)["']""", py.read_text()))
    missing = sorted(k for k in used if not k.endswith((".", "_")) and k not in en)
    assert used and not missing, missing


def test_language_comes_from_the_environment(monkeypatch):
    assert i18n.resolve() == ("en", "default")
    monkeypatch.setenv("LANG", "es_ES.UTF-8")
    assert i18n.resolve() == ("es", "system")
    monkeypatch.setenv("ARIADNE_LANG", "en")
    assert i18n.resolve() == ("en", "env")
