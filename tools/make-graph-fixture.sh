#!/usr/bin/env bash
# Writes the graphs the compiler gives for its fixture repos (nix/compiler/tests/graphs.nix,
# `fixtures`), so the CLI and the graph's JSON Schema are tested against real compiler
# output: tests/fixtures/graph.json (repo, the CLI's fixture) and
# tests/fixtures/graphs/<name>.json (the others). The Nix suite fails while they are stale.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p tests/fixtures/graphs
nix eval --json --impure --expr '
  let lib = (builtins.getFlake (toString ./.)).inputs.nixpkgs.lib;
  in (import ./nix/compiler/tests/graphs.nix { inherit lib; }).fixtures' | python3 -c '
import json, sys
for name, doc in json.load(sys.stdin).items():
    path = "tests/fixtures/graph.json" if name == "repo" else f"tests/fixtures/graphs/{name}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(path, "written")
'
