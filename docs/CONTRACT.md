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
| `ariadne/graph.py` | the CLI's views, checks, explanations and edits; `run_edits` is the one path every edit takes (lock, `--expect`, `--base`, write and undo guarded by hashes) | — |
| `ariadne/tomledit.py` | comment-keeping TOML edits | — |
| `ariadne/ops.py` | ops (SPEC §1.6): canonical form, trailers, pure `apply`/`apply_all`, `commutes`, `ariadne ops` (read-only Git) | — |
| `ariadne/core.py`, `cli.py`, `i18n.py` | errors, `SCHEMA`, process, paths, flake root, the per-repository lock (`git_dirs`, `lock_path`, `repo_lock`) and signals (`signals_raise`, `Interrupted`); argument parsing; catalogs | — |
| `ariadne/i18n/<lang>/compiler*.json` | compiler messages: `compiler.json` and one `compiler-<area>.json` per area (`-legacy`, `-nix`, `-roles`; the compiler reads all of them) | — |
| `ariadne/i18n/<lang>/graph.json`, `core.json`, `ops.json` | CLI messages | — |
| `tests/` | pytest: the CLI against `tests/fixtures/graph.json`, the schema (`test_graph_schema.py` with `minischema.py`), i18n | — |
| `tests/test_ops*.py` | ops: format and table (`test_ops.py`), commutation properties (`test_ops_props.py`), Git (`test_ops_git.py`) | — |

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

## 4. Ops and what builds on them

`ariadne/ops.py` imports from `graph.py` (`parse_target`, `OP_ARGS`, `USE_KEY`,
`OFF_KEY`); `graph.py` imports `ops.canonical_list` only inside `_edit_cmd` and
`_batch_cmd`, for the `ops` field of their results (the one place the two meet, kept
to two lines, so `graph.py` can change around it). `ops.apply` repeats the file step of
`graph.plan_edit` (what goes into `tomledit.edit`) without the graph's checks;
`tests/test_ops.py::test_apply_is_what_spec_writes` keeps the two equal. If
`plan_edit` changes how it edits a file, change `apply` with it (or make `plan_edit`
call it).

The API, for callers in this repository:

| Name | Use |
|---|---|
| `canonical(op, target, args)`, `canonical_list(edits)`, `from_json(obj)` | make or read back an op (`OpError` `ops_invalid` / `ops_version`) |
| `dumps(op)`, `trailer(op)`, `TRAILER`, `VERSION` | its compact JSON and trailer line |
| `target_file(target)`, `key(op)`, `FILES`, `SPEC_FILE` | its file and key |
| `apply(text, op)` → `(text, "applied" \| "already")` | one op on one file's text (`None`: absent); `OpError` `ops_bad_file` / `ops_not_a_list` / `ops_cannot_edit` |
| `apply_all(texts, ops)` → `(texts, statuses)` | in order over `{path: text \| None}`; `ReplayError` (`index`) |
| `commutes(a, b)` | `independent` / `same` / `clash` |
| `commit_entry(repo, prefix, sha)`, `log(repo, rev)` | the Git side of `ariadne ops` |

**Next: `ariadne replay --onto REV` (not built).** It takes the local ops (from
`log(repo, "REV..HEAD")`, refusing commits with `manual: true` or a merge), reads
REV's spec files (the blob reader `_blobs`), and for each op in order: `already` if
`apply` says so on the current texts; `clash` if it clashes (`commutes`) with an op in
`log(repo, "BASE..REV")` (BASE the merge base) and is not `already`; `precondition` if
`apply` raises (or, when it writes, `spec batch` refuses it with the graph's checks);
else `applied`. It writes through `spec batch` (one evaluation, undo on new errors),
so the only new code is the classification; it never commits, and its result lists
each op with its class and the `ops` to put in the commit nixctl makes.
