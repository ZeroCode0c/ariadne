# Ariadne — internal contract

What [SPEC.md](SPEC.md) fixes for users stays there, and why things are the way they
are is in [DESIGN.md](DESIGN.md). This file is for whoever changes Ariadne next: where
each thing lives, the rules for adding to it, and how the areas meet, so that work in
parallel never picks the same name or edits the same lines.

## 1. File map

| Path | What it holds | Exports (names in `self`) |
|---|---|---|
| `nix/compiler/default.nix` | the arguments, how parts are joined, the public interface | — |
| `nix/compiler/common.nix` | vocabulary (`files`, `scopes`, `kinds`, `ownedKinds`, `merges`, `reserved`, `fileKinds`), messages (`M`), errors (`err`, `warn`, `format`), small helpers | `files scopes kinds ownedKinds merges reserved catalogs readCatalog english local show M fileKinds fileOf setFile fileKindOf err warn format names arrow relative isNameList isUnion nameList` |
| `nix/compiler/catalog.nix` | loading and normalizing primitives, the name analysis of their code (`leaks`), `validateCatalog` | `checkWord normalizeSlot halvesOf levelOf normalizePrimitive nixFiles loadPrimitive catalog mentions codeOf hardHome leakCheck leaks validateCatalog` |
| `nix/compiler/conformance.nix` | conformance and debt (`[pending]` and `[legacy]`) | `pendingKinds debtOf conformanceReport` |
| `nix/compiler/spec.nix` | checking one spec file, the set files, the node table | `checkFile checkSets nodesOf` |
| `nix/compiler/walk.nix` | reachability under cuts; set containment | `walk containsOf` |
| `nix/compiler/resolve.nix` | layers and "the nearest decides" (`resolveSlot`), every check of one host (`diagnose`), `resolve` | `sourceDefault sourceFile sourceSet fromSets fromFile resolveSlot diagnose resolve` |
| `nix/compiler/load.nix` | reading the TOML spec files from `root` (and passing the Nix spec along) | `setsDir setData load` |
| `nix/compiler/legacy.nix` | legacy nodes: their files, debt, shape and the `legacyOf` check | `isLegacy legacyHalves legacyPaths legacyFiles legacyDebtOf legacyDebt legacyShape legacyEntry legacyErrors` |
| `nix/compiler/nixspec.nix` | the Nix spec (`spec`): its checks, its merge with the TOML side, Nix layer sources | `nixSpec nixPath posIn specTree nixLabel checkNix mergeFile mergeSets mergeSources sourceNix nixLayers tomlExists specFilesOf nixDoc specSets` |
| `nix/compiler/roles.nix` | roles between machines inside sets | `rolePart roleHostsWith roleHostsData roleTakes roleSpec roleSets roleView roleHolders` |
| `nix/compiler/modules.nix` | mounting halves (`wrap`), read-only options, `nixosModule`, `homeModule` | `allowed wrap option optionsOf halvesIn onList hostName nixosModule homeModule` |
| `nix/compiler/graph.nix` | the graph document (schema 2) | `toContract graph` |
| `nix/compiler/tests/default.nix` | the Nix suite (`tools/test-compiler.sh`, `checks.compiler`) | — |
| `nix/compiler/tests/graphs.nix` | the fixture graphs (`fixtures`, written by `tools/make-graph-fixture.sh`) and those only read live (`live`) | — |
| `nix/compiler/tests/repo`, `repo-roles`, `nix-only` | fixture repos: TOML (with a legacy node), roles (TOML plus `spec.nix`), Nix only | — |
| `docs/graph.schema.json` | the JSON Schema of the graph | — |
| `ariadne/graph.py` | the CLI's views, checks, explanations and edits | — |
| `ariadne/tomledit.py` | comment-keeping TOML edits | — |
| `ariadne/scope.py` | the scope warning `graph_wide_effect` (SPEC §1.4): pure, reads a graph document and one edit | `wide_effect`, `message`, `simulate`, `results`, `owners` |
| `ariadne/core.py`, `cli.py`, `i18n.py` | errors, `SCHEMA`, process, paths, flake root; argument parsing; catalogs | — |
| `ariadne/i18n/<lang>/compiler*.json` | compiler messages: `compiler.json` and one `compiler-<area>.json` per area (`-legacy`, `-nix`, `-roles`; the compiler reads all of them) | — |
| `ariadne/i18n/<lang>/graph.json`, `core.json` | CLI messages | — |
| `ariadne/i18n/<lang>/scope.json` | the scope warning's messages (`i18n.catalog` globs every `*.json`: no registry) | — |
| `tests/` | pytest: the CLI against `tests/fixtures/graph.json`, the schema (`test_graph_schema.py` with `minischema.py`), i18n | — |

## 2. Rules for changes

- Parts are `{ lib, self, <arguments it uses>, ... }: let inherit (self) …; in { … }`.
  A name is defined by **one** part (the compiler throws otherwise). A new area is a
  new file added to `files` in `default.nix`; prefer a new file to growing someone
  else's.
- Shared lists (`kinds`, `reserved`, `fileKinds` frames, `files`, the error codes in
  SPEC §1.2 and in `docs/graph.schema.json`) get one line per area, appended, so
  parallel merges stay trivial.
- A graph change updates SPEC §1.2, `docs/graph.schema.json` (closed: an undocumented
  field fails `tests/test_graph_schema.py`) and the fixtures
  (`tools/make-graph-fixture.sh`; the Nix suite fails while they are stale). Within
  schema 2 the graph only gains fields; removing, renaming or changing a meaning is
  schema 3, and every reader of `schema` follows (`ariadne/core.py` here; the Atlas
  viewer and nixctl outside this repository).
- Every change: Nix tests under `nix/compiler/tests` (they run in both languages),
  CLI tests if the CLI changes, messages in both languages, SPEC for what it fixes,
  DESIGN (both languages) for why.

## 3. Where the areas meet

- **`diagnose`** (resolve.nix) is where everything joins, in this order: the Nix spec
  merged into the host, users and sets (`mergeSources`), the set check extended with
  role parts (`roleSets`), the roles view (`roleView`), then the layers of each slot:
  `fromSets` (TOML or Nix side of each set) ++ `roles.layers` (role parts and reads)
  ++ `fromFile` (own files, each split by side). Errors add `legacyErrors` after
  `needsErrors`, then `roles.errors`.
- **Roles × Nix.** `others` (the hosts roles look at) defaults to `roleHostsWith
  spec`: every host on disk or in the Nix spec, each with both sources merged, so a
  host written only in Nix holds roles. The Nix side keeps `take`, `roles` and
  `from` (`checkNix`); `mergeFile` joins `take`/`from` key by key and role parts like
  a set (`frame`, `prefix`), with `source_conflict` for a value both give
  differently. `roleView` gets the sets' `origins`, so a part value or a read written
  only in Nix carries `attr`/`path`/`line`. Errors in `roles`, `from` or `take`
  written in Nix are still reported against the TOML file name (those checks run on
  the merged data).
- **Legacy × the rest.** A legacy node is a node like any other for `use`, `off`,
  sets, role parts and the Nix spec; `legacyErrors` names the file whose `use`
  brought it (for a `use` written in Nix, the TOML file of that entry).
- **The CLI** knows the new kinds through `source_text` (sources `nix`, `set` with
  `role`/`attr`, `role`), `nodes` (role parts are cuttable nodes) and `_conformance`
  (the legacy line).
- **Scope × `spec`** (not wired yet: `ariadne/scope.py` is pure and stands alone). Where
  `spec` has planned an edit and before it writes (after the checks of SPEC §1.4, on the
  graph it evaluated first), call `scope.wide_effect(doc, {"op", "target", "args"},
  here)`; a result goes, with `"message": scope.message(w)`, in the output's
  `warnings` list (a new field of the `spec` JSON; in a batch one entry per edit, each
  with its `index`, all computed on the graph from before the batch). Without `--json`,
  print the message as a warning line. It never blocks: `--yes` still writes. `here`
  comes from a new `--here TARGET` option (and an optional `"here"` key in a batch
  entry); without it, pass None. `owners()` is where #9 (who owns a set) plugs in; it
  returns `[]` until the graph has that field. The replica of reachability in
  `scope.py` follows `walk.nix`, `diagnose` (resolve.nix) and `roleSets` (roles.nix):
  a change there needs the same change there, and `tests/test_scope.py` checks it
  against the fixtures and, with nix, against the compiler on edited fixture repos.
