# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Ops (SPEC §1.6): every `spec`/`spec batch --json` result has `ops`, the edits in a
  canonical, versioned form (`{"v":1,"op","target","args"}`); `Ariadne-Op:` commit
  trailers; `ariadne ops REV` / `REV1..REV2` lists each commit's ops and whether
  they reproduce it (`manual`); `ariadne ops commutes` and `ops.commutes`
  (`independent` / `same` / `clash`), with property tests.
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

### Changed

- The graph is **schema 2** (new kinds, sources and fields; nothing removed). The
  CLI reads only 2 and its `--json` documents say 2. Readers that check
  `schema == 1` must accept 2.
