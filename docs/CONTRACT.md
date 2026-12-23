# Ariadne — internal contract

What [SPEC.md](SPEC.md) fixes for users stays there, and why things are the way they
are is in [DESIGN.md](DESIGN.md). This file is for whoever changes Ariadne next: where
each thing lives, the rules for adding to it, and how the areas meet, so that work in
parallel never picks the same name or edits the same lines.

## 1. File map

| Path | What it holds | Exports (names in `self`) |
|---|---|---|
| `nix/compiler/default.nix` | the arguments, how parts are joined, the public interface | — |
| `nix/compiler/common.nix` | vocabulary (`files`, `scopes`, `kinds`, `ownedKinds`, `merges`, `reserved`, `fileKinds`), messages (`M`), errors (`err`, `warn`, `format`), small helpers | `files scopes kinds ownedKinds merges mapTypes reserved catalogs readCatalog english local show M fileKinds fileOf setFile fileKindOf err warn format names arrow relative isNameList isUnion isKeys nameList` |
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
| `nix/compiler/tests/repo`, `repo-roles`, `repo-keys`, `nix-only` | fixture repos: TOML (with a legacy node), roles (TOML plus `spec.nix`), maps merged by `keys` (TOML plus `spec.nix`), Nix only | — |
| `docs/graph.schema.json` | the JSON Schema of the graph | — |
| `docs/diff.schema.json` | the JSON Schema of `ariadne diff --json` (SPEC §1.7) | — |
| `ariadne/graph.py` | the CLI's views, checks, explanations and edits; `run_edits` is the one path every edit takes (lock, `--expect`, `--base`, write and undo guarded by hashes) | — |
| `ariadne/tomledit.py` | comment-keeping TOML edits | — |
| `ariadne/ops.py` | ops (SPEC §1.6): canonical form, trailers, pure `apply`/`apply_all`, `commutes`, `ariadne ops` (read-only Git) | — |
| `ariadne/infer.py` | `ariadne ops infer` (SPEC §1.6): the pure `infer_file(path, before, after)` (ops from the data of both sides, exact when `ops.apply_all` reproduces the bytes) and the read-only Git side (`changed`, `run`); `ops._ops_cmd` dispatches to it | `infer_file infer changed run cmd` |
| `ariadne/replay.py` | `spec replay --onto REV` (SPEC §1.9): the pure classification of local ops over REV and the run in a `--base` worktree; registered by `graph.register` under `spec` | `parse_input text_step graph_step classify pending applied run document register` |
| `ariadne/scope.py` | the scope warning `graph_wide_effect` (SPEC §1.4): evaluates the edit and each alternative in a scratch checkout and compares graphs with `diff.py` | `warnings wide_effect message narrowing check_here TreeEvaluator owners` |
| `ariadne/scope_heuristic.py` | the reachability model that only proposes cuts for the scope warning | `world trees reach active simulate cut_matches catalog_nodes` |
| `ariadne/core.py`, `cli.py`, `i18n.py` | errors, `SCHEMA`, process, paths, flake root, the per-repository lock (`git_dirs`, `lock_path`, `repo_lock`) and signals (`signals_raise`, `Interrupted`); argument parsing and `commands` (`commands_doc`, SPEC §1.8); catalogs | — |
| `ariadne/diff.py` | `diff(before, after, host)` (pure), its text (`render`), the per-revision cache and the `diff` subcommand | `diff is_empty render register graph_of_rev rev_cache_path` |
| `ariadne/i18n/<lang>/compiler*.json` | compiler messages: `compiler.json` and one `compiler-<area>.json` per area (`-legacy`, `-nix`, `-roles`; the compiler reads all of them) | — |
| `ariadne/i18n/<lang>/graph.json`, `core.json`, `ops.json`, `diff.json`, `scope.json`, `replay.json` | CLI messages (`ops.json`: `ariadne ops`; `diff.json`: `ariadne diff`; `scope.json`: the scope warning; `replay.json`: `spec replay`; `i18n.catalog` globs every `*.json`: no registry) | — |
| `tests/` | pytest: the CLI against `tests/fixtures/graph.json`, the schema (`test_graph_schema.py` with `minischema.py`), i18n, the diff (`test_diff.py`) | — |
| `tests/test_ops*.py` | ops: format and table (`test_ops.py`), commutation properties (`test_ops_props.py`), Git (`test_ops_git.py`) | — |
| `tests/test_ops_infer.py` | `ops infer`: properties over random op sequences (exact means byte-identical replay), the reasons a change is not exact, and Git (working tree, `--staged`, untracked, intent-to-add, deletions, the round trip with `ops REV`) |
| `tests/test_replay.py` | `spec replay`: properties of `classify` on texts, preconditions from the fixture graph, the CLI on a throwaway repository (fake loader, fake `nix` for the reference lock) | — |
| `tests/test_keys_merge.py` | maps merged by `keys`: `explain` key by key and the host view on the `keys` fixture, `spec` against a Nix spec giving part of the map, the scope warning's per-key alternatives, and a throwaway flake end to end | — |
| `tests/test_set_ops.py` | the set and role ops (`new-set`, `rm-set`, `describe`, `take`, `untake`): the file step, existence along a sequence, the commutation rows and `needs`, properties over sequences mixing every op, `spec` and `spec batch` on the fixture repos (`repo`, `repo-roles`), `--base` with a deleted file, `ops infer` round trips, replay with the dependency on `new-set`, the scope warning for `untake` | — |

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
- **Scope × `spec`.** `graph.run_edits(…, scope=hook)` calls the hook once per command
  (`hook(before, after, tree, state)`, from `graph.scope_hook`) after planning (dry run)
  or after a check that kept the edit (`--yes`), never for an edit that was undone, and
  puts its list in `result["warnings"]`. `scope.warnings` makes the scratch checkout
  (`graph.base_checkout(repo, None)`: HEAD plus `git diff HEAD`, or the `--base` tree
  run_edits already has), puts back the files the edits were planned from (`state`,
  after `--yes` wrote them), and for each narrowing edit calls `scope.wide_effect(before,
  op, ev, here, after)` with a `TreeEvaluator` (`read`, `evaluate(texts)`: write, `load`,
  put back). Everything it reports comes from `diff.diff` between evaluated graphs; the
  only Python model is `scope_heuristic.py` (reachability, for proposing cuts: `world`,
  `trees`, `simulate`, `cut_matches`), which follows `walk.nix`, `diagnose`
  (resolve.nix) and `roleSets` (roles.nix). If it drifts the cost is a missed or an
  unverified alternative, never a wrong one; `tests/test_scope.py` checks it against
  the fixtures and, with nix, against the compiler. `owners()` is where #9 (who owns a
  set) plugs in; it returns `[]` until the graph has that field.

## 4. Ops and what builds on them

`ariadne/ops.py` owns the op vocabulary (`OP_ARGS` with `OPTIONAL`, `arity`,
`arg_list`/`named_args`; `TARGET_KINDS`, `FILE_OPS`, `RESERVED`; `USE_KEY`, `OFF_KEY`,
`DESCRIPTION_KEY`, `TAKE_KEY`, `parse_target`) and the file step of every edit
(`apply`); `graph.py` imports them
(and re-exports the names) and `plan_edit` keeps only the graph's checks (names,
scopes, the Nix spec, `owned_in_use`, the noop messages) before calling `ops.apply`.
So `spec`, `spec batch` and replaying commits edit a file with one implementation;
`tests/test_ops.py::test_apply_is_what_spec_writes` still checks the two agree on
random edits. `ops.py` imports nothing from `graph.py`.

The API, for callers in this repository:

| Name | Use |
|---|---|
| `canonical(op, target, args)`, `canonical_list(edits)`, `from_json(obj)` | make or read back an op (`OpError` `ops_invalid` / `ops_version`) |
| `dumps(op)`, `trailer(op)`, `TRAILER`, `VERSION` | its compact JSON and trailer line |
| `target_file(target)`, `key(op)`, `FILES`, `SPEC_FILE` | its file and key |
| `target_of(path)` | the inverse of `target_file` (None: no target has that file) |
| `apply(text, op)` → `(text, "applied" \| "already")` | one op on one file's text (`None`: absent; the result is `None` only after `rm-set`); `OpError` `ops_bad_file` / `ops_not_a_list` / `ops_cannot_edit` / `ops_set_exists` |
| `settle(op, text, sure)` → `(text, sure)` | whether a file exists after an op along a sequence (an empty file `new-set` made stays, one only written into goes when it ends empty); `apply_all`, `graph.FileState` and `replay.classify` all use it |
| `apply_all(texts, ops)` → `(texts, statuses)` | in order over `{path: text \| None}`; `ReplayError` (`index`) |
| `commutes(a, b)` | `independent` / `same` / `clash` |
| `needs(a, b)`, `named_set(op)`, `set_of(op)` | `a` needs `b`'s `new-set` (it names the set or edits its file); the set an op names; the set an op's target is |
| `roles_of(value)`, `take_value(roles)` | a `[take]` entry as a list of roles; the one shape `take` writes |

Map slots (`set`/`unset` of `P.S.KEY`, SPEC §1.4) rest on `tomledit`: `[table.sub]`
headers are tables named `"P.S"` (`tables(text)`, `has_key(text, table, key)` tell the
form a map is written in), `drop_table(text, name)` removes one, and `format_value`
writes a dict as an inline table. `ops._apply_map_key` picks the form; `graph.plan_edit`
checks the slot is a map (`_is_map`: "attribute set" in the catalog's type).
| `commit_entry(repo, prefix, sha)`, `log(repo, rev)` | the Git side of `ariadne ops` |

**The set and role ops** (`new-set`, `rm-set`, `describe`, `take`, `untake`, SPEC §1.4)
need the state a batch has reached, not only the graph: `graph.FileState` keeps it
(texts, and which files exist by `ops.settle`) for `plan_batch_status` and
`replay.classify`, and `plan_edit` reads it through `texts` (`None`: absent). The
graph-side helpers in `graph.py`: `set_exists`, `known_nodes` (the node table with sets
made or removed earlier), `set_users` (what `rm-set` refuses on, scanning every spec
file on disk plus `nix_spec` and the sets' role parts), `reaches_role` (for `take`: the
reachability model of `scope_heuristic.py` over the graph with the batch's files
overlaid), `check_set_name`. `reaches_role` is the one place where that model
**refuses** an edit rather than only proposing one (the compiler only warns for a take
it does not reach), so a drift from `walk.nix` there costs a wrong refusal: keep
`tests/test_scope.py::test_the_heuristic_reproduces_the_fixture_trees` and the
`take` cases of `tests/test_set_ops.py` in step with the compiler. A deleted file is
an edit whose `new` is `None`; `_write_files` unlinks it (the index is left alone) and
`_restore` writes it back.

**`ops infer` (built, `ariadne/infer.py`, SPEC §1.6).** It only builds ops and judges
them with `ops.apply_all`: a change to `apply` or to `tomledit` changes which files are
exact, never the rule. nixctl calls it on the working tree with base `HEAD` for the
paths it is about to commit and splits the commit by `files[].exact`; the exact files
go in with the top-level `ops` as trailers.

**`spec replay --onto REV` (built, `ariadne/replay.py`, SPEC §1.9).** The caller
(nixctl) brings both lists: the local ops (`log(repo, "BASE..HEAD")`, after refusing
manual commits and merges) and the upstream ones (`log(repo, "BASE..REV")`). Ariadne
does not read them from Git itself, so the caller decides what counts as local.
`replay.classify(local, upstream, step)` is the only new logic and is pure: `step(texts,
op)` returns the edit `graph.plan_edit` would plan (`text_step`: `ops.apply` on plain
texts, for the property tests; `graph_step`: `plan_edit(…, idempotent=True)` on REV's
graph, for the CLI). Statuses, in order: `already` (the step says so), `clash` (an
upstream op clashes by `commutes`, or an earlier held-back local op is not
`independent`), `precondition` (the step raised), `applied`. `replay.run` reuses the
`--base` machinery of `graph.py` as it is: `base_checkout`, `_apply_files(…, cache=False)`
for the one evaluation at the end, `_write_main` for `--yes`, `check_expect`,
`repo_lock`, `signals_raise`. A change to those functions changes `replay` too; its
tests (`tests/test_replay.py`) cover the shared rules (worktree removed on every way
out, `graph_concurrent_edit`, new errors, the reference lock reaching `nix eval`).

## 5. `ariadne diff REV1 [REV2]`

Built as planned (SPEC §1.7). `diff.py` reaches outside itself in two places only:
`graph.base_checkout(repo, commit)` inside `_graph_at` (the temporary worktree of
`--base`), and `graph.evaluate` for the working tree. The per-revision cache
(`graph_of_rev`, `rev_cache_path`, `REV_CACHE_KEEP`) is diff.py's; nothing else writes
under `cache_dir/rev/`. Tests (`tests/test_diff.py`, no Nix): a throwaway repository,
`_graph_at` faked and counted (cache hits, the lock in the key, corrupt entries,
pruning), and the real `_graph_at` with `graph.load` faked (the worktree is gone after a
success and after a failing evaluation).

## 6. Commands and front ends

`ariadne commands` (SPEC §1.8) reads the parser's subcommands (`cli.build_parser`), and
`spec_ops` from `ops.OP_ARGS`, so a new subcommand or edit op is listed, and therefore
delegated by nixctl and offered by a viewer, as soon as it is registered there: that makes it part of the contract, and it needs its SPEC section
before it ships. Renaming or removing one is a new `schema`. The `cache` paths come from
`core.paths`; a new cache under `cache_dir` that watchers or front ends should know
about is added to `cache` (adding a key is compatible).
