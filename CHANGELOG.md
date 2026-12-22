# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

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
