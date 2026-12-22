"""ariadne command line: graph | check | explain | spec | ops | diff | commands (docs/SPEC.md §1).

Errors are a document on stdout with --json ({"schema": 2, "error": {code, message}})
and a line on stderr without it; either way the exit code is 2.
"""

from __future__ import annotations

import argparse
import os
import sys

from . import __version__, diff, graph, i18n, ops
from .core import SCHEMA, AriadneError, Interrupted, emit, paths, t


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ariadne", description=t("core.description"))
    parser.add_argument("--version", action="version", version=f"ariadne {__version__}")
    parser.add_argument("--lang", help=t("core.opt_lang"))
    parser.add_argument("--flake", metavar="PATH", help=t("core.opt_flake"))
    parser.add_argument("--reference-lock-file", metavar="PATH", help=t("core.opt_lock"))
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    graph.register(sub)
    ops.register(sub)
    diff.register(sub)
    c = sub.add_parser("commands", help=t("core.cmd_commands"))
    c.add_argument("--json", action="store_true")
    c.set_defaults(func=_commands_cmd, _commands=sub)
    return parser


def commands_doc(sub) -> dict:
    """What `ariadne commands --json` prints (SPEC §1.8): every subcommand, in the order
    they are registered, so a front end (nixctl) delegates them without a list of its own,
    and the edit ops `spec` takes (`spec_ops`), so it can tell what this version edits."""
    p = paths(create=False)
    return {"schema": SCHEMA, "version": __version__, "commands": list(sub.choices), "spec_ops": list(ops.OP_ARGS),
            "cache": {"graph": str(p.cache_dir / "graph.json"), "rev": str(p.cache_dir / "rev" / str(SCHEMA))}}


def _commands_cmd(args) -> int:
    doc = commands_doc(args._commands)
    if args.json:
        emit(doc)
    else:
        for name in doc["commands"]:
            print(name)
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # --lang must apply before the parser builds its (localized) help texts.
    for i, a in enumerate(argv):
        if a == "--lang" and i + 1 < len(argv):
            i18n.set_lang(argv[i + 1])
        elif a.startswith("--lang="):
            i18n.set_lang(a.split("=", 1)[1])
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.reference_lock_file:
        os.environ[graph.LOCK_ENV] = args.reference_lock_file
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    try:
        return int(args.func(args) or 0)
    except AriadneError as e:
        if getattr(args, "json", False):
            emit({"schema": SCHEMA, "error": e.document()})
        else:
            print(f"ariadne: {e.message}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Interrupted as e:  # SIGTERM / SIGHUP during an edit, after its cleanup
        return 128 + e.signum


if __name__ == "__main__":
    sys.exit(main())
