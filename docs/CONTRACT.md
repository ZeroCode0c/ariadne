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
| `docs/diff.schema.json` | the JSON Schema of `ariadne diff --json` (SPEC §1.7) | — |
| `ariadne/graph.py` | the CLI's views, checks, explanations and edits; `run_edits` is the one path every edit takes (lock, `--expect`, `--base`, write and undo guarded by hashes) | — |
| `ariadne/tomledit.py` | comment-keeping TOML edits | — |
| `ariadne/ops.py` | ops (SPEC §1.6): canonical form, trailers, pure `apply`/`apply_all`, `commutes`, `ariadne ops` (read-only Git) | — |
| `ariadne/scope.py` | the scope warning `graph_wide_effect` (SPEC §1.4): evaluates the edit and each alternative in a scratch checkout and compares graphs with `diff.py` | `warnings wide_effect message narrowing check_here TreeEvaluator owners` |
| `ariadne/scope_heuristic.py` | the reachability model that only proposes cuts for the scope warning | `world trees reach active simulate cut_matches catalog_nodes` |
| `ariadne/core.py`, `cli.py`, `i18n.py` | errors, `SCHEMA`, process, paths, flake root, the per-repository lock (`git_dirs`, `lock_path`, `repo_lock`) and signals (`signals_raise`, `Interrupted`); argument parsing; catalogs | — |
| `ariadne/diff.py` | `diff(before, after, host)` (pure), its text (`render`) and the `diff` subcommand | `diff is_empty render register` |
| `ariadne/i18n/<lang>/compiler*.json` | compiler messages: `compiler.json` and one `compiler-<area>.json` per area (`-legacy`, `-nix`, `-roles`; the compiler reads all of them) | — |
| `ariadne/i18n/<lang>/graph.json`, `core.json`, `ops.json`, `diff.json`, `scope.json` | CLI messages (`ops.json`: `ariadne ops`; `diff.json`: `ariadne diff`; `scope.json`: the scope warning; `i18n.catalog` globs every `*.json`: no registry) | — |
| `tests/` | pytest: the CLI against `tests/fixtures/graph.json`, the schema (`test_graph_schema.py` with `minischema.py`), i18n, the diff (`test_diff.py`) | — |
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

`ariadne/ops.py` owns the op vocabulary (`OP_ARGS`, `USE_KEY`, `OFF_KEY`,
`parse_target`) and the file step of every edit (`apply`); `graph.py` imports them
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

## 5. Planned: `ariadne diff REV1 [REV2]`

What is built today is `diff --graphs A B` (SPEC §1.7): pure, on two documents. The
step after it compares two revisions of the flake, so nixctl can show what received
changes do before applying them. Nothing below is in SPEC yet; it goes there with the
code. It needs the temporary-worktree evaluation that `graph.py` is gaining for
`--base REV`, and nothing else from outside `diff.py`.

1. **Arguments.** `ariadne diff REV1 [REV2] [--host H] [--json]`: positional `revs`
   (one or two), mutually exclusive with `--graphs` (neither: argparse usage error).
   One revision compares it with the working tree as it is on disk (uncommitted
   edits included); two compare the revisions. Each is resolved in the flake's root
   with `git rev-parse --verify --end-of-options REV^{commit}`; failure is the new
   code `diff_unknown_rev` (message key `diff.unknown_rev`, both languages).
2. **Evaluating a revision.** Through the `--base` machinery, called from one
   adapter in `diff.py` (`_graph_at(config, commit)`), so a rename in `graph.py`
   touches one line: `git worktree add --detach <tmp> <commit>` in a fresh
   `tempfile.mkdtemp()`, the same `graph.load` with `Config(repo=<tmp>)` (same
   attributes, timeout and errors: a failure is `graph_eval_failed` with the
   revision named), and `git worktree remove --force <tmp>` plus `git worktree prune`
   in a `finally`. The working tree (one revision given) is `graph.evaluate(config)`
   as today, which also refreshes `cache_dir/graph.json`; a revision's graph never
   touches that file (it is the graph of what is on disk, §1.1).
3. **Per-revision cache.** `$XDG_CACHE_HOME/ariadne/rev/<schema>/<commit>-<lock>.json`,
   with `<commit>` the full hash and `<lock>` the first 16 hex digits of the SHA-256 of
   `git show <commit>:flake.lock` (`nolock` without one). A commit fixes its own
   files, but the lock in the key keeps the entry honest if the evaluation is ever
   given another lock (an `--override-input`, a reference lock file) and makes the
   key say what the graph depends on; `<schema>` keeps graphs of another schema
   apart. A hit is read and checked with `graph.validate`; a file that does not parse
   or validate is removed and the revision evaluated again. A miss is written
   atomically (temporary file and rename, like `write_cache`); a cache that cannot be
   written does not fail the command. The working tree is never cached (it has no
   commit). Pruning: after a write, keep the 64 newest files by mtime.
4. **Output.** The same document as `--graphs`, plus one field added to
   `docs/diff.schema.json` and SPEC §1.7 then: `"revs": {"before": {"rev", "commit"},
   "after": {"rev", "commit"}}`, with `commit` null for the working tree (`revs` is
   null with `--graphs`). The text prints both revisions above the summary.
5. **Tests** (`tests/test_diff.py`, no Nix needed): a throwaway Git repository in
   `tmp_path` with two commits, `_graph_at` replaced by a fake that returns a fixture
   graph per commit and counts calls; a second run hits the cache (no call); a
   different `flake.lock` gives a different key; a corrupt cache file is rebuilt; an
   unknown revision is `diff_unknown_rev`; the temporary worktree is gone after a
   success and after a failing evaluation (`git worktree list`).
