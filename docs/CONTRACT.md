# Ariadne — internal contract for the work in progress

What [SPEC.md](SPEC.md) fixes for users stays there. This file is for whoever changes
Ariadne next, in parallel: where each thing lives, who owns which file, and the names
each task will add, so that two tasks never pick the same name or edit the same lines.
Everything under "Proposed" is a **proposal**: the task that owns it may change it, but
then it updates this file first and tells the others.

## 1. File map

| Path | What it holds | Exports (names in `self`) |
|---|---|---|
| `nix/compiler/default.nix` | the arguments, how parts are joined, the public interface | — |
| `nix/compiler/common.nix` | vocabulary (`files`, `scopes`, `kinds`, `ownedKinds`, `merges`, `reserved`, `fileKinds`), messages (`M`), errors (`err`, `warn`, `format`), small helpers | `files scopes kinds ownedKinds merges reserved catalogs readCatalog english local show M fileKinds fileOf setFile fileKindOf err warn format names arrow relative isNameList isUnion nameList` |
| `nix/compiler/catalog.nix` | loading and normalizing primitives, the name analysis of their code (`leaks`), `validateCatalog` | `checkWord normalizeSlot halvesOf levelOf normalizePrimitive nixFiles loadPrimitive catalog mentions codeOf hardHome leakCheck leaks validateCatalog` |
| `nix/compiler/conformance.nix` | conformance and debt | `pendingKinds debtOf conformanceReport` |
| `nix/compiler/spec.nix` | checking one spec file, the set files, the node table | `checkFile checkSets nodesOf` |
| `nix/compiler/walk.nix` | reachability under cuts; set containment | `walk containsOf` |
| `nix/compiler/resolve.nix` | layers and "the nearest decides" (`resolveSlot`), every check of one host (`diagnose`), `resolve` | `sourceDefault sourceFile sourceSet fromSets fromFile resolveSlot diagnose resolve` |
| `nix/compiler/load.nix` | reading TOML spec files from `root` | `setsDir setData load` |
| `nix/compiler/modules.nix` | mounting halves (`wrap`), read-only options, `nixosModule`, `homeModule` | `allowed wrap option optionsOf halvesIn onList hostName nixosModule homeModule` |
| `nix/compiler/graph.nix` | the graph document | `toContract graph` |
| `nix/compiler/roles.nix` | roles between machines inside sets (SPEC §2.6) | `rolePart roleHostsData roleTakes roleSpec roleSets roleView roleHolders` |
| `nix/compiler/tests/` | the Nix suite (`tools/test-compiler.sh`, `checks.compiler`) | — |
| `ariadne/graph.py` | the CLI's views, checks, explanations and edits | — |
| `ariadne/tomledit.py` | comment-keeping TOML edits | — |
| `ariadne/core.py`, `cli.py`, `i18n.py` | errors, process, paths, flake root; argument parsing; catalogs | — |
| `ariadne/i18n/<lang>/compiler*.json` | compiler messages: `compiler.json` and one `compiler-<area>.json` per new area (the compiler reads all of them) | — |
| `ariadne/i18n/<lang>/graph.json`, `core.json` | CLI messages | — |

Rules for parts: each is `{ lib, self, <arguments it uses>, ... }: let inherit (self) …; in { … }`.
A name is defined by **one** part (the compiler throws otherwise). A new area is a new
file added to `files` in `default.nix`; prefer a new file to growing someone else's.

## 2. Ownership in wave 1

| Task | Owns (may change freely) | May touch elsewhere (only this) |
|---|---|---|
| **T2** Nix as a spec source, merged with TOML | new `nix/compiler/nixspec.nix`, `load.nix`, `compiler-nix.json` | `default.nix`: the new argument and the `files` entry; `resolve.nix`: `sourceFile`/`fromFile` and the layer list in `diagnose` (`layersIn` lines); `graph.py`: `source_text` for the new source kind |
| **T3** primitive kind `legacy` | new `nix/compiler/legacy.nix`, `conformance.nix`, `compiler-legacy.json` | `common.nix`: add `legacy` to `kinds`; `catalog.nix`: `normalizePrimitive`, `validateCatalog`; `modules.nix`: `wrap` (the exemption only); `graph.nix`: the catalog entry and `conformance` summary |
| **T4** roles between machines inside sets | new `nix/compiler/roles.nix`, `compiler-roles.json` | `common.nix`: `fileKinds` frames and `reserved`; `spec.nix`: `checkFile` frame keys; `resolve.nix`: a call into `roles.nix` from `diagnose` (no rewrite of `resolveSlot`); `modules.nix`: the extra read-only options; `graph.nix`: the new fields |
| **T6** DESIGN in English | new `docs/DESIGN.md` | reads this file; no code |

Shared lists (`kinds`, `reserved`, `fileKinds`, the `files` list, the error-code list
in SPEC §1.2) get one line per task, in the order T3, T2, T4, so merges stay trivial.
Every task: Nix tests under `nix/compiler/tests` (in both languages), the CLI tests if
the CLI changes, `tools/make-graph-fixture.sh` if the graph changes, and SPEC.md for
what it fixes. The graph stays `schema: 1` and only **gains** fields; T5 (wave 2) makes
schema 2 with a JSON Schema.

## 3. Proposed names

None of these exist yet.

### T2: Nix as a spec source

- Compiler argument `spec ? null`: an attrset (or a path to a `.nix` file that returns
  one) with the same tree as the TOML files:
  `{ hosts.<H> = { users; use; off; <primitive>.<slot> = …; }; users.<U> = { use; off; …; on.<H> = { … }; }; sets.<S> = { description; use; off; …; }; }`.
  The keys are the file frame keys, unchanged.
- Merging: a Nix entry and its TOML file are the **same level**. Lists of names (`use`,
  `off`, `users`) and `union` slots join; a `single` slot both give, with different
  values, is error code **`source_conflict`** (message keys `compiler.nix.*`).
- Layer source: `{"kind": "nix", "path": "<file>", "attr": "hosts.<H>.<p>.<s>"}`
  beside `default | file | set`.
- Graph: top level `"sources": ["toml", "nix"]` (the ones in use); per host,
  `"spec_files": {"toml": "<path>" | null, "nix": "<attr>" | null}`.
- CLI: `spec` keeps writing TOML only; editing a value that comes from Nix is refused
  with **`graph_from_nix`** (pointing at the attribute).

### T3: `legacy`

- `kind = "legacy"` in a primitive's `default.nix`; no `slots`, no `owns` (error code
  **`legacy_shape`**). Its halves are existing modules (`hosts/<H>/config.nix`…), mounted
  without the visibility rules but listed.
- Declaration key **`legacyOf = [ "<host>" ]`**: the hosts it may be used on (a legacy
  node is per machine on purpose).
- Graph: catalog entry `kind: "legacy"` and `"legacy": {"files": [...], "debt": N}`;
  `conformance` gains `"legacy": N` (nodes) and `"legacy_debt": N`.
- Message keys `compiler.legacy.*`.

### T4: roles between machines inside sets (built; SPEC §2.6 is the contract)

- Set frame keys **`roles`** and **`from`**; host frame key **`take`**
  (`[take] <set> = "<role>"` or a list). All three added to `reserved`.
- `[roles.<role>]`: `description`, `many` (default false), `use`, slot values,
  `from`. Its part is node `<set>/<role>` (graph `tree` kind `"role"`), below the set.
- **Deviation: the read is declared in the set, not in the slot.** `[from.<primitive>]
  <slot> = { role = "<role>"; slot? = "<primitive>.<slot>"; }` (in the common part or
  in a role's part), instead of a `fromRole` key in the primitive's declaration.
  Reason: primitives stay general (they know no set and no role name), the same
  primitive can be wired differently by two sets, and a read is a set layer, so "the
  nearest decides" and deviations apply unchanged. Without `slot`, the holder's name
  (replaces `host = true`).
- Layer source `{"kind": "role", "path", "set", "role", "hosts", "slot", "via",
  "attached_in"}`. **Deviation:** `hosts` (a list, also for single roles) instead of
  `host`, since a `many` role reads every holder. Part values keep `kind: "set"` with
  a `role` field.
- Error codes `role_missing`, `role_ambiguous` (single role, several holders: to every
  reader and holder) and **`role_chain`** (new: a slot written by a `from` read by
  another; it keeps evaluation free of recursion). `many = true`: any number of hosts,
  none included (an empty list, not `role_missing`).
- **Deviation: no `<namespace>.roles` option.** Halves get role values through slots,
  like everything else; an option listing holders would let halves branch on it.
  `modules.nix` is untouched.
- `diagnose` gains `others ? null` (`{ <host> = hostData; }`; null reads every
  `hosts/*/host.toml` through `load`). **For T2:** hosts that only exist in a Nix spec
  must reach `roleHostsData` (roles.nix) too.
- Graph: top level `"roles": {"<set>": {"<role>": ["<host>"]}}`; per host
  `"roles": [{"set", "role"}]`; per set `"roles"` and `"from"`; `frame_keys` gains the
  new keys. Message keys `compiler.role.*` in `compiler-roles.json`. The CLI fixture
  was not regenerated (only additions; left for T5).
- Touched outside roles.nix: `common.nix` (`reserved`, `fileKinds` frames),
  `default.nix` (`files`), `resolve.nix` (`diagnose`: `others`, `cs` through
  `roleSets`, `roleView`, `roles.layers` in both `layersIn` lines, errors, warnings,
  `detail.roles`, `kindOfNode` for parts), `graph.nix` (new fields), `graph.py`
  (`source_text` for `role`, parts in `nodes`). `spec.nix` needed no change.

### T6: DESIGN.md

- `docs/DESIGN.md`, English, neutral examples (`desktop`, `laptop`, `alice`); same
  section numbers as `DESIGN.es.md` so references survive; T2–T4 each add their
  section (§11 sources, §12 legacy, §13 roles: proposed numbers).
