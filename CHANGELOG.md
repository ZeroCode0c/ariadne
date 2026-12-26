# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- `[disconnected]` and `ariadne disconnected` (DESIGN §18, SPEC §2.2): a node that is in the
  catalog and in use on no machine is recorded with the date it stopped and why
  (`name = { since = "YYYY-MM-DD", why = "…" }`, in the conformance file beside `[pending]`
  and `[legacy]`), and the verb lists every disconnected node — declared or not — with its
  age. Disconnecting is not deleting, so this is expected; what was missing is that a
  decision and an oversight looked identical from outside, and that what is kept to be reused
  has to be findable. `check` suggests `unused_node` only for the undeclared ones, so the
  warning does not fight the principle, plus `stale_disconnected` (the note names a node that
  IS in use) and `unknown_disconnected` (it names a node the catalog does not have), the two
  ways such notes rot. The graph gains `disconnected` (schema 2, additive).
- `ariadne uses NAME`: which primitives' halves name something — the question `explain`
  cannot answer, since `explain` says who *gives* a value, not who consumes one. Deliberately
  textual (whole-word matches in code, comments dropped; it follows no indirection) and the
  output says so, in plain text and as `"textual": true` in `--json`.
- A `[pending]` entry carries `since`, the date it was recorded, and `check` prints each
  entry's age (`conformance.pending_files` in the graph; the CLI computes the age, since a
  pure Nix evaluation cannot know today's date). An entry without `since` is an error
  (`compiler.pending_no_date`). A count alone reads as a score: one entry sat at
  "1 pending, debt 0" for 157 days, with a debt that was true and meaningless, because the
  metric did not apply to that file. Note: `debt = 0` stays legal — it is a real measurement
  for a file that genuinely names no machine.

### Fixed
- A half asking for `inputs.<name>` that the instance does not pass is now a `catalog` error
  naming the file, the input and where to add it (`compiler.unknown_input`), instead of a bare
  missing-attribute error from Nix that mentions neither the curated list nor `flake.nix`. An
  access guarded with `or` (`inputs.tool or "none"`) is defensive and valid when nothing is
  passed, so it is not a requirement; a name used both ways is. The check is deliberately
  conservative — only literal accesses, comments dropped — because a missed one leaves things
  as they were while a false one would block a valid evaluation.

- `merge = "keys"` for attribute-set slots (`attrsOf …`, `lazyAttrsOf …`, `attrs`;
  SPEC §2.2, §2.3, DESIGN §5): every layer adds its keys and, for each key, the nearest
  layer that gives it decides, so a file (or `spec set … P.S.KEY`) that gives one key
  adds it to the default's and the sets' keys instead of replacing the map. Per key:
  a set beats the sets it contains, two sets that do not contain each other and
  disagree are a `conflict` on `P.S.KEY`, a file overriding a set's key is a deviation
  of that key. No layer removes a key a farther one gives (as with `union` items); a
  primitive that needs a key to be switched off gives its value type a "none" value,
  and a map decided whole stays `single`. `keys` on a type that is not an attribute
  set is a `catalog` error (`compiler.keys_not_map`). The TOML and Nix sides of one
  file join key by key (`source_conflict` on a key both give differently). A user's
  set asking a host `keys` map is met when each key it asks has that value.
- The graph (schema 2, additive): `merge` may be `keys`; on such a slot each layer
  has `keys` (the keys whose value it decides; `wins` when it decides any) and a
  deviation has `key`. `explain` shows a `keys` map key by key (each key's value and
  the layers that give it, the deciding one marked), `graph HOST` how many layers
  decide a key, deviations `P.S.KEY`. Fixture `tests/fixtures/graphs/keys.json`
  (`nix/compiler/tests/repo-keys`).
- `spec` with the Nix spec giving part of a `keys` map refuses only Nix's keys
  (`graph_from_nix`), since the two sides join. The scope warning's alternative for a
  `keys` map is a `set P.S.KEY` per key that changes, and reason `keys` when a key
  would go away.
- Set and role ops for `spec`, `spec batch`, ops and `spec replay` (SPEC §1.4, §1.6):
  `new-set set:S [DESCRIPTION]` (creates `sets/S.toml`, registered with
  `--intent-to-add`; `graph_bad_name`, `graph_name_taken`, `graph_set_exists`),
  `rm-set set:S` (deletes it; `graph_set_in_use` with `used_in` while any file uses,
  cuts or takes it), `describe set:S TEXT` (an empty TEXT removes the description;
  `graph_unknown_set`), `take`/`untake host:H SET ROLE` (`[take]`, one role a string,
  several a list; `graph_unknown_role`, `graph_role_unreached`). A batch plans them on
  the files the earlier edits left, so one batch can create, wire and delete sets.
  Results and `files` entries gain `deleted`. The op format stays version 1 (the
  vocabulary only grows: an older reader calls a commit with a new op manual).
  `ops.commutes` gains the rows for them (a set's existence is a key; `rm-set S`
  clashes with ops that name S), `ops.needs` (an op that names a set needs its
  `new-set`; `ops commutes --json` says it in `needs`), and `spec replay` holds back an
  op whose `new-set` was held back. `ops infer` infers them: a new set file starts with
  `new-set`, a deleted one is `rm-set` (exact), `description` is `describe`, `[take]` is
  `take`/`untake`. The scope warning looks at `untake` on `host:H` (other machines read
  the role); `rm-set` never warns (it is refused while it could change anything).
  `ariadne commands --json` gains `spec_ops`.
- Map slots (an attribute set, such as `attrsOf str`) edited one key at a time:
  `spec set TARGET P.S.KEY VALUE` and `unset TARGET P.S.KEY` (SPEC §1.4), in the form
  the file writes the map (an inline table rewritten in place, or a `[P.S]` subtable
  with comments kept; a new map becomes a subtable right after `[P]`); the last key
  removed removes the slot. `set P.S {…}` replaces a whole map (inline tables are now
  a value `spec` writes). `graph_not_a_map`, `ops_not_a_table`. Ops keep v1 (`P.S.KEY`
  args); commutation per key, a whole map against one of its keys clashes; `ops infer`
  infers per-key changes. tomledit edits `[table.sub]` and writes inline tables.
- The graph (schema 2, additive): per host `take`, what its spec takes as written;
  `nix_spec` entries gain `take` (hosts) and `description` (sets) when the Nix spec
  gives them, so `spec` refuses to edit those in TOML (`graph_from_nix`).
- `ariadne ops infer [--base REV] [--staged] [PATH…] [--json]` (SPEC §1.6): the ops of
  uncommitted spec changes (working tree, or the index with `--staged`; untracked,
  intent-to-add and deleted files included), per file `exact` when replaying them with
  `ops.apply` gives the same bytes, else a `reason` (`format`, `reorder`, `frame`,
  `shape`, `data`, `deleted`…); the top-level `ops` are the exact files' ones, ready
  as trailers. `ops.target_of(path)`, the inverse of `target_file`.
- `ariadne spec replay --onto REV [--yes] [--expect PATH=SHA256…] [--json]` (SPEC §1.9):
  local ops (stdin `{"local": [...], "upstream": [...]}`) applied idempotently, in order,
  to REV's files in a temporary worktree; each is `applied`, `already`, `clash`
  (returned in `pending`, with the op it clashes with) or `precondition` (with the
  error `spec` gives); one evaluation at the end; `--yes` writes only files that are
  as at REV (`graph_concurrent_edit` otherwise); `replay_invalid`.
- `nix flake init -t github:ZeroCode0c/ariadne#compiler`: an example flake with two
  machines, one user, four primitives, a set, a cut and a role between the machines;
  `checks.template` compiles its spec, and CI runs its `nix flake check` against the
  checkout.
- `docs/COMPARISON.md`: the same tasks with plain NixOS modules, den, Clan and Ariadne,
  and what Ariadne does not do.
- `--reference-lock-file PATH` / `$ARIADNE_REFERENCE_LOCK_FILE`: every evaluation reads that
  lock instead of the flake's own (for front ends that keep a machine's lock outside
  the repo); `diff`'s per-revision cache is keyed by it.

### Changed

- tomledit keeps a list written one item per line in that layout when its items
  change (SPEC §1.5): attaching and then detaching a name, or `add` then `remove`,
  gives the file back byte for byte instead of rewriting the list on one line. The
  lines of the items that stay keep their comments; a new item gets a line after the
  last one; the trailing comma style is kept. `ops infer` calls such item edits exact.
- README (English and Spanish) rewritten for people who do not know the project: the
  problem, the core ideas, a quick start with the template, the commands and the
  status.

### Added

- `ariadne commands [--json]`: the subcommands, the contract they follow (`schema`) and
  the cache paths, so front ends such as nixctl delegate every listed command verbatim
  without a list of their own (SPEC §1.8).
- `ariadne diff REV1 [REV2]`: the diff between two revisions of the flake, or a
  revision and the working tree, each evaluated in a temporary worktree and kept in a
  per-revision cache (`$XDG_CACHE_HOME/ariadne/rev/<schema>/<commit>-<lock>.json`);
  the diff document gains `revs`; `diff_unknown_rev`.
- The scope warning `graph_wide_effect` in every `spec` and `spec batch` result
  (`warnings`, and a warning line in text): a narrowing edit (`off`, `detach`,
  `unset`, `remove`) of a set or a `user.toml` that changes two or more destinations
  lists them (`affects`) with narrow alternatives in each destination's own file.
  Both come from the compiler: the edit and each alternative are evaluated in a
  scratch checkout of the working tree (or of `--base REV`) and compared with
  `ariadne diff`; alternatives that are not confirmed are `unmatched` with reason
  `unverified`. `--here TARGET` (and `"here"` in a batch entry; `graph_bad_here`)
  keeps only the alternatives for one destination. It never blocks a write.
- Ops (SPEC §1.6): every `spec`/`spec batch --json` result has `ops`, the edits in a
  canonical, versioned form (`{"v":1,"op","target","args"}`); `Ariadne-Op:` commit
  trailers; `ariadne ops REV` / `REV1..REV2` lists each commit's ops and whether
  they reproduce it (`manual`); `ariadne ops commutes` and `ops.commutes`
  (`independent` / `same` / `clash`), with property tests.
- `ariadne diff --graphs BEFORE AFTER [--host H] [--json]`: what a change does per
  machine and user (nodes on and off with their path, values with the layer on each
  side, roles, new and fixed errors, legacy debt) and to the catalog and sets, with a
  summary first; `docs/diff.schema.json`.
- The configuration compiler (`lib.compiler`) and the graph CLI (`ariadne graph`,
  `check`, `explain`, `spec`, `spec batch`), split out of nixctl with their history.
- A watchable graph cache at `$XDG_CACHE_HOME/ariadne/graph.json`.
- Primitive kind `legacy`: an existing module enters the graph as one node, mounted
  as it is, only on the hosts in its `legacyOf`, cuttable, and counted as conformance
  debt (its lines of code) that can only go down.
- The spec in Nix: the compiler's `spec` argument (an attrset, a `.nix` file or a
  function) has the tree of the TOML files and merges with them as the same level;
  a value both give differently is `source_conflict`. Layers say the attribute and
  line; the graph gains `sources`, `spec_files` and `nix_spec`; `ariadne spec`
  refuses to edit what Nix decides (`graph_from_nix`).
- Roles between machines inside sets: `[roles.<role>]` parts, `[take] <set> = "<role>"`
  on hosts and `[from.<primitive>] <slot> = { role, slot? }` reads, with
  `role_missing`, `role_ambiguous` and `role_chain`. Hosts written only in Nix hold
  roles too.
- `docs/graph.schema.json`, a JSON Schema (2020-12) of the graph, and tests that
  validate the compiler's real output against it.
- `docs/DESIGN.md`, the design in English (§11 sources, §12 legacy, §13 roles in
  both languages).
- `ariadne check` prints the legacy part of conformance; `explain` names role parts
  and role reads, also when they come from Nix.
- Safer edits for tools that share the repository: `spec` and `spec batch` take
  `--expect PATH=SHA256` (and `"expect"` in a batch object; `graph_stale`),
  `--base REV` (checked on a temporary worktree of REV, written only into files that
  are as at REV) and `--idempotent` (status `already` instead of `graph_noop`;
  batches report `statuses`). Edit documents report `status`, `old_sha256`,
  `sha256` and `base`.
- Compiler error `owned_in_use`: a node a primitive owns may not be named in `use`
  (attach its origin and cut the rest); `spec attach` refuses it
  (`graph_owned_in_use`).

### Changed

- `spec` edits files through `ops.apply`, the same code that replays ops from
  commits; a target whose file would leave the spec directories is `graph_bad_target`.
- Edits lock per repository, at `<git common dir>/ariadne.flock` (shared by every
  worktree; outside git, `$XDG_STATE_HOME/ariadne/locks/`), instead of one lock for
  the whole machine; files are read and planned under the lock.
- Undoing an edit leaves alone a file someone else changed meanwhile
  (`graph_concurrent_edit`, with its `paths`), and a file is written only if it is
  still what the edit was planned from.

- The graph is **schema 2** (new kinds, sources and fields; nothing removed). The
  CLI reads only 2 and its `--json` documents say 2. Readers that check
  `schema == 1` must accept 2.
