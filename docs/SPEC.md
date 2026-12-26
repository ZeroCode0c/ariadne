# Ariadne — specification

This file is the **contract** of Ariadne: the graph document the compiler publishes,
the CLI that reads and edits it, and the compiler itself. Tools built on top (nixctl,
the Atlas viewer) depend on what is fixed here. To change the contract, write the
change here first; never change it silently. The internal file map and who owns what
for work in progress: [CONTRACT.md](CONTRACT.md).

**Compatibility with nixctl**, where this started: `nixctl.lib.compiler` re-exports
`lib.compiler` with `namespace` defaulting to `"nixctl"` (and a deprecation warning),
the CLI also reads a flake's `nixctl.graph`, and nixctl forwards every command this CLI
lists (`ariadne commands`, §1.8) to it unchanged, with the same JSON. nixctl records
`spec` edits in commits as ops (§1.6).

## 1. Configuration graph (the `ariadne` CLI)

Storage answers *what the store holds*; this answers *what each machine is made
of and why*. The flake splits its configuration into **primitives** (a service,
a program, a package list…) whose modules stay general, and **spec files** that
fill the primitives' **slots** per machine, per user, per user on one machine,
or in **sets** (named groups of values that anyone can attach). The flake
compiles all of that and publishes the result; the CLI reads it, shows it at any
depth, explains a value and edits the spec files. It never decides a value
itself and never applies anything: an edit only changes a file, and only if the
flake still compiles afterwards.

The graph is produced by Ariadne's compiler (§2), which a flake imports as
`ariadne.lib.compiler`; the CLI only depends on this contract, so another generator
that writes it works too.

**The flake.** `--flake PATH` (before the command), else `$ARIADNE_FLAKE`, else the
nearest directory from the current one up that has a `flake.nix` (none:
`flake_not_found`).

**The lock.** `--reference-lock-file PATH` (before the command), else
`$ARIADNE_REFERENCE_LOCK_FILE`: every evaluation Ariadne runs (the graph, `check`,
`spec` and its `--base` worktrees, the revisions of `diff`) reads that lock instead of
the flake's `flake.lock`, with `nix eval --reference-lock-file`, and never writes one.
A front end that keeps a machine's own lock outside the repo passes it, so the graph is
the one the machine builds. A path that is not a file is `graph_bad_lock`. The
per-revision cache of `diff` is then keyed by that file, not by the commit's lock. Ariadne reads no configuration file of its own or of anyone
else's: a tool that wraps it (nixctl) passes `--flake`.

**Errors.** With `--json`, an expected failure is the document
`{"schema":2,"error":{"code","message"}}` on stdout (some codes add fields to
`error`, such as `paths` for `graph_stale`; readers ignore fields they do not know);
without it, one line
`ariadne: <message>` on stderr. Either way the exit code is 2. `code` is always
English; messages follow `--lang CODE`, else `$ARIADNE_LANG`, else the system's
`LC_ALL`/`LC_MESSAGES`/`LANG`, else English. A `spec` interrupted by SIGTERM or
SIGHUP cleans up (§1.4) and exits 128 + the signal; by Ctrl-C, 130.

### 1.1 Where the graph comes from

`nix eval --json --no-write-lock-file .#ariadne.graph` in the flake (a top-level
flake output, not per system: it holds no derivations); a flake without it is asked
for `nixctl.graph` (the name from before Ariadne had its own repository). Neither →
`graph_unsupported`; evaluation error → `graph_eval_failed` with the tail of
Nix's error; wrong shape → `graph_invalid`. Ariadne never reads its graph from a
cache (Nix's evaluation cache already makes it fast, and every edit changes it),
but it **writes** one for watchers: every successful evaluation (`graph`, `check`,
`explain`, `spec` and `spec batch`, before and after an edit) replaces
`cache_dir/graph.json` (`$XDG_CACHE_HOME/ariadne/graph.json`, by default
`~/.cache/ariadne/graph.json`) atomically (temporary file
and rename) with the same bytes `graph --json` prints. After `spec --yes` or
`spec batch --yes` it is the graph of what is on disk: the new one if the edit is
kept, the one from before if it was undone (or, when someone else's edit was left in
place, §1.4, the graph evaluated again; left as it was if that fails). With
`--base`, the graphs of the temporary checkout never reach the cache: after a write
the main checkout is evaluated again and that graph is the cache (left as it was if
it fails to evaluate). A failed evaluation leaves it as it
was, and a cache that cannot be written does not fail the command. A viewer
(Atlas-Config) watches that file to see edits made from anywhere.

### 1.2 Graph document (schema 2)

[graph.schema.json](graph.schema.json) is its JSON Schema (2020-12): every field below,
closed (`additionalProperties: false`), so the tests catch a field the compiler adds
without writing it there. Within one schema number the document only **gains** fields
(and the JSON Schema with them); renaming, removing or changing the meaning of a field
is a new number. Readers ignore keys they do not know. The CLI reads only its own number
and says so otherwise (`graph_invalid`), and its own `--json` documents carry the same
number.

**From 1 to 2** (wave 1). New fields: `sources`, `nix_spec`, `roles` (top level);
per host `spec_files` and `roles`; per user `spec_files`; per set `spec_files`, `from`
and `roles`; catalog entries of the new kind `legacy` with their `legacy` field;
`conformance` gains `in_legacy`, `legacy`, `legacy_debt` (and `in_primitives` no longer
counts legacy files); `frame_keys` gains `take` (host), `roles` and `from` (set). New
values: kind `legacy`; tree node kind `role`; layer source kinds `nix` and `role`, and
`role`/`attr`/`line` on `set` sources; error codes `legacy_shape`, `legacy_host`,
`source_conflict`, `role_missing`, `role_ambiguous`, `role_chain`; later, within 2, `owned_in_use`. A deviation's `file`
may be null (a value from an inline Nix spec). Nothing was removed or renamed: the
number changed because readers of 1 cannot know the new kinds and sources.

**Within 2, for editing sets and roles** (the `spec` ops `take`/`untake`, `describe`):
per host `take`, what its spec takes as written (TOML and Nix together), `{set: [role…]}`
with a string read as one role, whether or not the host holds it (`roles` is what it
holds: the difference is a take its tree does not reach, or of an unknown set or role);
`nix_spec` entries gain `take` (a host's, the same shape) and `description` (a set's),
only when the Nix spec gives them.

**Within 2, for maps merged key by key** (`merge = "keys"`, §2.2): the catalog's `merge`
gains the value `keys`; on such a slot each `Layer` has `keys`, and a deviation of one
of its keys has `key` (below). Other slots' layers and deviations have neither field.

```json
{
  "schema": 2,
  "generator": "ariadne compiler",
  "namespace": "ariadne",
  "files": {"host": "hosts/{host}/host.toml", "user": "users/{user}/user.toml",
            "user@host": "users/{user}/on/{host}.toml", "set": "sets/{set}.toml"},
  "frame_keys": {"host": ["users", "use", "off", "take"], "user": ["use", "off"], "user@host": ["use", "off"],
                 "set": ["use", "off", "description", "roles", "from"]},
  "accepts": {"host": ["host"], "user": ["user"], "user@host": ["user", "user@host"],
              "set": ["host", "user", "user@host"]},
  "catalog": [{
    "name": "engine", "kind": "service", "path": "modules/engine", "level": "host",
    "description": "…", "halves": ["system"], "needs": [],
    "owns": [{"name": "engine/wipe", "kind": "fragment", "level": "user", "into": "shell",
              "description": "…", "halves": ["user"]}],
    "slots": {"access": {"scope": "user", "type": "boolean", "required": false,
                         "merge": "single", "default": true, "description": "…"}}
  }],
  "sets": {"studio": {"path": "sets/studio.toml", "description": "…", "use": ["engine", "base"],
                      "off": [], "values": {"engine": {"extra": ["gimp"]}},
                      "used_by": [{"host": "desktop", "user": null, "cuts": ["tui/aliases"]}],
                      "spec_files": {"toml": "sets/studio.toml", "nix": null},
                      "from": {"viewer": {"port": {"role": "server", "slot": "beacon.port"}}},
                      "roles": {"server": {"many": false, "description": "…", "use": ["beacon"],
                                           "values": {}, "from": {}}}}},
  "roles": {"studio": {"server": ["desktop"]}},
  "hosts": {"desktop": {
    "ok": true, "file": "hosts/desktop/host.toml",
    "spec_files": {"toml": "hosts/desktop/host.toml", "nix": "hosts.desktop"},
    "errors": [{"code": "scope", "file": "hosts/desktop/host.toml", "message": "error[scope]: …"}],
    "warnings": [{"file": "…", "message": "…"}],
    "users": ["alice"], "use": ["studio"], "off": ["tui/aliases"], "take": {"studio": ["server"]},
    "active": ["engine", "tui"],
    "tree": [{"name": "studio", "kind": "set", "via": ["studio"], "file": "hosts/desktop/host.toml", "on": false}],
    "cuts": [{"node": "tui/aliases", "via": ["studio", "base", "tui", "tui/aliases"], "file": "hosts/desktop/host.toml", "by": "hosts/desktop/host.toml"}],
    "deviations": [{"ref": "engine.x", "value": 2, "set": "studio", "set_value": 1, "file": "hosts/desktop/host.toml"}],
    "sets": [{"name": "studio", "via": ["studio"], "attached_in": "hosts/desktop/host.toml"}],
    "values": {"engine": {}},
    "roles": [{"set": "studio", "role": "server"}],
    "user_values": {"alice": {"files": {"user": "…", "user@host": "…"}, "use": [], "off": [],
                              "spec_files": {"user": {"toml": "…", "nix": "users.alice"},
                                             "user@host": {"toml": null, "nix": null}},
                              "off_by_file": {"user": [], "user@host": []},
                              "use_by_file": {"user": [], "user@host": []}, "own_sets": [],
                              "active": ["engine", "tui"], "tree": [Node], "cuts": [Cut], "deviations": [Deviation],
                              "sets": [SetUse], "values": {"engine": {"access": Slot}}}}
  }},
  "suggestions": [{"code": "unused_set", "set": "old", "message": "…"}],
  "sources": ["toml", "nix"],
  "nix_spec": {"hosts/desktop/host.toml": {"attr": "hosts.desktop", "path": "spec.nix", "line": 3,
                                           "use": ["studio"], "off": [], "users": ["alice"],
                                           "values": {"engine": {}}}},
  "conformance": {"files": 80, "in_primitives": 10, "in_legacy": 2, "pending": 68, "debt": 27,
                  "by_kind": {"program": 28}, "legacy": 1, "legacy_debt": 14}
}
```

- The same document is kept in `cache_dir/graph.json` (§1.1).
- `files`: where each kind of spec file lives (`{host}`, `{user}`, `{set}` are
  replaced). `frame_keys`: keys of the file itself rather than of a primitive:
  `use` (the nodes it uses) and `off` (the nodes it cuts). `accepts`: which slot
  scopes a file of that kind may write.
- Nodes are sets, primitives and the nodes primitives own (`<primitive>/<name>`),
  each name unique. `level`: where a node is switched, `host` (it has a system
  half) or `user`. `active`: nodes on for the host (for a user: `user_values.<u>.active`).
- `tree`: every node reachable from `use`, with the first path to it (`via`) and
  the file that started that path. `cuts`: every place a cut stopped a path;
  `file` is where that path started and `by` the file whose `off` stopped it (the
  host's, the user's, `on/<host>.toml` or a set's). `off_by_file`: a user's own
  `off`, per file (`off` is both together); `use_by_file` the same for `use`. `own_sets`: the sets the
user brings through their own `use`, even when the host brings them too.
  `deviations`: values the own file decides against its sets (on a `keys` slot, one per
  key it decides against them, with `"key"`; `value` and `set_value` are that key's). A role's part (§2.7)
  appears in `tree` as node `<set>/<role>` with `kind: "role"`, never in `sets`. `used_by`: who
  uses a set (a host, or a user whose `own_sets` has it) and what each of them cuts below it.
- `kind` ∈ `fact | policy | package | program | service | setting | legacy` (owned:
  `fragment | effect`). A `legacy` entry (§2.2) has no slots and no owned nodes, and
  one more field, `"legacy": {"files": [path…], "debt": N, "hosts": [host…]}`: the
  files it is made of (sorted, relative to the flake), its debt (their lines of code)
  and its `legacyOf`. Other entries do not have that field. `scope` ∈ `host | user | user@host`. `merge` ∈ `single`
  (the nearest decides) | `union` (lists: every layer adds its items) | `keys` (attribute
  sets: every layer adds its keys, the nearest decides each key).
- `Slot` = `{"value", "defined": bool, "layers": [Layer…]}`. `Layer` =
  `{"level", "value", "wins": bool, "source"}`; levels are 0 default < 1 set
  < 2 own file < 3 the user's file for this machine. On a `keys` slot a layer's `value`
  is the map it gives and it also has `"keys": [key…]`, the keys whose value it decides
  (sorted; each key of the slot's `value` is in exactly one layer's `keys`), and `wins`
  is whether it decides any; a layer that gives a key a nearer one overrides lists it
  in `value` and not in `keys`. `source` is
  `{"kind": "default"}`, `{"kind": "file", "path"}`, `{"kind": "nix", "path",
  "line", "attr"}` (the value is written in the Nix spec, §2.6: `attr` is its
  attribute, `hosts.desktop.engine.x`, and `path`/`line` where it is written, either
  of them null when unknown), `{"kind": "set", "path", "set", "via",
  "attached_in"}` (with `"role"` when the value is in a role's part) or, for a value
  read from a role (§2.7), `{"kind": "role", "path", "set", "role", "hosts", "slot",
  "via", "attached_in"}`: `hosts` are the holders it was read from (one, or every
  holder of a `many` role), `slot` the `<primitive>.<slot>` read, or null for their
  names; `path` is the set file that says to read it. A set's value (a part's value,
  a read) written only in Nix also has `attr` and `line`, and its `path` is the `.nix` file.
- Where the spec comes from (§2.6): `sources` lists the ones in use (`toml`, `nix`).
  `spec_files` (per host, per user's file, per set) gives, for each source, the TOML
  file that exists (else null) and the Nix attribute that defines it (else null).
  `nix_spec` holds, by the TOML path of each file, what the Nix spec gives it (only
  what passes its checks): `attr`, `path`, `line`, `use`, `off`, `values` (and
  `users` and `take` for a host, `description` for a set, when it gives them); `{}`
  without a Nix spec.
- `roles` (top level): who holds each role of each set, over every host with a host
  file or a Nix entry (not only the ones the graph was asked for). Per host, `roles`: the roles it
  holds; `take`: the roles its spec takes, `{set: [role…]}` in the order written (a take
  it does not hold, because its tree does not reach the part or the set or role is
  unknown, is in `take` and not in `roles`; the compiler warns or errs for it). Per set, `roles`: its declared roles (`many`, `description`, `use`, `values`,
  `from`), and `from`: what its common part reads, `{primitive: {slot: {role, slot}}}`.
- `suggestions[].code` ∈ `drop_member` (everyone who uses the set cuts that
  node in their own file — a cut made by the set itself or by a set inside it does
  not count, and a node the set already cuts is never suggested) | `unused_set`. `conformance` is null unless the flake asks for it (§2.3); `files` =
  `in_primitives` + `in_legacy` + `pending` (files under `conformance.modules`), `legacy`
  counts legacy nodes and `legacy_debt` adds up their debt.
- `errors[].code` ∈ `scope | unknown | shape | type | missing | catalog |
  visibility | hosting | requirement | conflict | cycle | dependency |
  conformance | legacy_shape | legacy_host | source_conflict | role_missing | role_ambiguous | role_chain |
  owned_in_use`; `message` is the compiler's own text, in the language the flake
  chose (§2.4). A host with errors does not build.

### 1.3 Views

| Command | Text | `--json` |
|---|---|---|
| `graph` | one line per machine (ok or N errors, users, sets, active primitives) and where each set is used; exit 1 if a machine has errors | the whole document |
| `graph HOST` | users, sets (with `via`), each active primitive with its values and their winning source (or, for `union`, how many layers add to it; for `keys`, how many decide a key), off primitives, errors and warnings | `{"schema":2,"host",…the host object}` |
| `graph HOST PRIMITIVE` | every slot with scope, type, merge, description and values | `{"schema":2,"host","primitive":catalog entry,"active","values","user_values"}` |
| `graph --sets` | each set: description, includes, values, where it is used | `{"schema":2,"sets","used_by":{set:[{"host","user","via","attached_in"}]}}` |
| `check` | per machine: ok / errors / warnings; exit 1 if any error | `{"schema":2,"ok","hosts":{H:{"ok","errors","warnings"}}}` |
| `explain HOST P.S [--user U]` | the value and every layer, the winner marked ✓; for a `keys` map, key by key (each key's value and the layers that give it, the one that decides it marked ✓), then the layers that give no key | `{"schema":2,"host","user","primitive","slot","scope","merge","type","active","value","defined","layers"}` |
| `diff --graphs A B [--host H]` | what changes from A to B, summary first (§1.7) | the diff document (§1.7) |
| `diff REV1 [REV2] [--host H]` | the same between two revisions of the flake, or a revision and the working tree (§1.7) | the diff document with `revs` |
| `uses NAME` | which primitives' halves name NAME: the reverse of `explain`, which says who *gives* a value. Textual on purpose — whole-word matches in code, comments dropped, no indirection followed — and the output says so | `{"schema":2,"name","textual","uses":[{"primitive","kind","file"}]}` |
| `disconnected` | what is in the catalog and in use on no machine of the graph, declared or not, with the date the decision was recorded, why, and its age (DESIGN §18) | `{"schema":2,"disconnected":[{"name","kind","declared","since","why"}]}` |
| `commands` | the subcommands, one per line (§1.8) | `{"schema":2,"version","commands","cache"}` |

A user-scope slot needs `--user` unless the machine hosts exactly one user.

### 1.4 Guarded edits (`spec`)

`ariadne spec OP TARGET … [--yes] [--expect PATH=SHA256…] [--base REV] [--idempotent]
[--here TARGET] [--json]`. TARGET is `host:NAME`,
`user:NAME`, `user:NAME@HOST` or `set:NAME`; its file comes from `files`.

| OP | Arguments | Change in the target file |
|---|---|---|
| `set` | `P.S VALUE` | `[P] S = VALUE`; VALUE is a TOML literal (`true`, `3`, `"x"`, `["a"]`, `{ a = "x" }`), anything else a string |
| `set` | `P.S.KEY VALUE` | one key of a map slot (an attribute set): `KEY = VALUE` in the map, in the form the file writes it (below) |
| `unset` | `P.S` | removes `S` (and `[P]` if nothing is left in it; a map written as `[P.S]` goes with its lines) |
| `unset` | `P.S.KEY` | removes one key of a map slot; the last key removed removes the slot from the file |
| `add` / `remove` | `P.S ITEM` | adds / removes ITEM in the file's own list; only for list slots. `remove` of an item that comes from elsewhere is refused (`graph_noop`), pointing at `explain` |
| `attach` / `detach` | `NODE` | adds / removes NODE (a set or a primitive) in the top-level `use` list; `attach` of a node a primitive owns is `graph_owned_in_use` (attach its origin), `detach` of one is allowed |
| `off` / `on` | `NODE` | adds / removes NODE (any node, at any depth) in the top-level `off` list; a user may not cut a host-level node (`graph_wrong_scope`) |
| `new-set` | `[DESCRIPTION]` | creates the file of `set:S`: empty, or `description = DESCRIPTION` (an empty DESCRIPTION is none) |
| `rm-set` | — | deletes the file of `set:S`; refused while anything uses, cuts or takes the set |
| `describe` | `TEXT` | `description = TEXT` in the file of `set:S`; an empty TEXT removes the key |
| `take` / `untake` | `SET ROLE` | adds / removes ROLE in `[take] SET` of `host:H`'s file: one role is written `SET = "ROLE"`, several a list (`SET = ["server", "viewer"]`, in the order taken); removing the last drops the key (and `[take]` if nothing is left in it) |

`new-set`, `rm-set` and `describe` take only a `set:S` target, `take` and `untake` only
`host:H` (roles belong to machines, §2.7); any other target is `graph_bad_target`.

The CLI writes only TOML. An edit of what the Nix spec decides for the same file
(`nix_spec`) is refused with `graph_from_nix`, naming the attribute and where it is
written: `set` of a `single` slot Nix gives, `unset` of a slot only Nix gives, `add`
of an item Nix already lists, `remove` of an item only Nix lists, `attach`/`off` of a
name Nix already lists and `detach`/`on` of one only Nix lists, `describe` of a set whose
Nix entry gives a `description`, `take` of a role the Nix entry already takes and `untake`
of one only it takes, and `rm-set` of a set the Nix spec defines at all (removing the
TOML file would not remove the set). What joins it stays writable: new items of a
`union` slot or list, `set` of a `union` slot, keys of a `keys` map Nix does not give,
other slots, other roles.

Before writing: the target must exist (`graph_unknown_host`, a user must be
hosted somewhere, `graph_unknown_user`), the slot must exist and its scope be in
`accepts` for that kind of file (`graph_wrong_scope`, saying where it goes),
`attach`, `detach`, `off` and `on` need an existing node, and a set may not use itself. An edit that would change
nothing is `graph_noop` (with `--idempotent`, status `already`: below).

**Map slots.** A slot whose type is an attribute set (the catalog's `type` says
"attribute set", as `attrsOf str` does) can be edited one key at a time with `P.S.KEY`
(KEY a bare key), or set whole with an inline table. A `single` map is one value: the
nearest layer that gives it decides it whole, so a file that gives one key gives the
map. A `keys` map (§2.2) joins every layer key by key, so a file that gives one key
adds it to what the farther layers give (`explain` shows the result). `set`/`unset` of
`P.S.KEY` is `graph_not_a_map` on a slot that is not a map, or
when the file's `P.S` holds something other than a table; the Nix spec
giving a `single` map at all is `graph_from_nix` for `set`, and for an `unset` of a key
the file does not give. For a `keys` map only the keys the Nix spec gives are Nix's
(the two sides join key by key, §2.6): `set` of such a key, and `unset` of one the file
does not give, are `graph_from_nix`; a whole `set P.S {…}` is refused only when it
shares a key with Nix's map. The key goes where the file has the map: rewritten in place in an
inline table (`apps = { kitty = "pywal" }`, its trailing comment kept), or as a line of
its own in a `[P.S]` subtable (comments kept); a map the file does not give yet becomes
a `[P.S]` subtable right after `[P]` (at the end without `[P]`). Removing the last key
leaves no `{}` behind: the file stops giving the slot (an empty table is no table,
§1.5), and lower layers show again; to give an explicit empty map, `set P.S {}`. A
whole `set P.S {…}` or `unset P.S` replaces a `[P.S]` subtable (with its comments) by
the inline value or by nothing. Map keys written as dotted keys (`apps.kitty = "x"`
inside `[P]`) are refused (`graph_cannot_edit`), not guessed.

**Sets and roles.** A set *exists* when the graph has it (from a TOML file, the Nix spec
or both) or, in a batch, when an earlier edit created its file; one an earlier edit
removed does not. The other ops keep their old rule for `set:S` targets: they write the
file whether or not the set exists, so an `attach set:S x` still creates `sets/S.toml`;
`new-set` is the explicit way, and the one `ops` and `spec replay` can follow (§1.6).

- `new-set set:S [DESCRIPTION]`: S must be a name the compiler takes for a set: not
  empty, not `.` or `..`, without `/`, `\` or a control character, and not a reserved
  word (`users`, `use`, `off`, `description`, `host`, `on`, `take`, `roles`, `from`):
  `graph_bad_name`. Nor the name of a primitive (`graph_name_taken`): nodes share one
  namespace (DESIGN §4); hosts and users are not nodes, so a set may be called like one.
  A set that exists already is `graph_noop` (`already`) when DESCRIPTION is not given or
  is its description, and `graph_set_exists` when it has another (change it with
  `describe`). The file is new, so it is registered with `git add --intent-to-add`; with
  no description it is empty (an empty set, which is valid). A name that is not a bare
  TOML key (`[A-Za-z0-9_-]+`) makes a set the editor cannot `take` (below).
- `rm-set set:S`: a set that does not exist is `graph_noop` (`already`). It is
  `graph_set_in_use` while any spec file but its own uses S (`use`, or a role's `use` in
  another set), cuts S or one of its parts (`off` naming `S` or `S/ROLE`; a dangling cut
  is refused too, not cleaned up), or takes one of its roles (`[take] S`), in TOML on disk
  (every host, user and set file, also of hosts the flake does not build) or in the Nix
  spec. `error.used_in` lists them, `[{"file", "key", "name"}]` sorted by file and key
  (`key` is `use`, `off`, `take` or `roles.ROLE.use`; `name` what it names; an entry from
  the Nix spec also has `attr`), so a front end can offer the edits that free it
  (`detach`, `on`, `untake`, in the files listed). The file is deleted from the working
  tree (left in Git's index: Git shows it deleted, the flake no longer sees it); results
  say `"deleted": true`.
- `describe set:S TEXT`: S must exist (`graph_unknown_set`). `already` (with
  `--idempotent`) when the file says TEXT already, or has no description and TEXT is
  empty; as with `set`, without the flag the same text is written again (`changed`).
- `take host:H SET ROLE`: SET must exist (`graph_unknown_set`) and declare ROLE
  (`graph_unknown_role`, listing its roles), and the host must be able to hold it: its
  tree, after the edits before it in a batch, reaches SET and does not cut `SET/ROLE`
  (`graph_role_unreached`: attach the set first, or `on` the cut). That is judged with
  the Python model of reachability the scope warning uses (`scope_heuristic.py`, which
  follows the compiler's walk), since a take it does not reach is only a warning for the
  compiler (`dead_take`); the evaluation after writing still guards everything else
  (`role_ambiguous` when another host holds a single role, say). Taking a role the file
  takes already is `graph_noop` (`already`).
- `untake host:H SET ROLE` checks no names, so it can clean up a take whose set or role
  is gone; a role the file does not take is `graph_noop` (`already`).
- SET (in `[take]`) must be a bare key for the editor (§1.5): `graph_cannot_edit`
  otherwise.

Without `--yes` nothing is written: the unified diff is printed (`--json`:
`{"schema":2,"op","file","created","deleted","diff","status","old_sha256","sha256","base","written":false,…}`;
`deleted` is true only for `rm-set`, whose `sha256` is then null and whose diff removes
every line).
With `--yes`, under the repository's lock (below): the graph is evaluated, the
file is read and the edit planned, the file is written atomically (a new file, and
its directories, are created and registered with `git add --intent-to-add`, since a
flake only sees files Git knows), the graph is evaluated again, and if that
fails or any machine has an error it did not have before, the file is put back
byte for byte (a new file is removed and unregistered) and the command exits 1.
Errors that were already there do not block an edit; errors it fixes are
counted. Result fields: `written`, `reverted`, `failure` (`{code,message}` or
null), `new_errors` (`[{host,message}]`), `fixed_errors` (count),
`new_warnings` (the compiler's warnings the edit adds), and `warnings` (Ariadne's own
warnings about the edit, the scope warning below). Exit 1 when `reverted` or `failure`
is set.

Every `--json` edit document also says: `status`, `"changed"` or `"already"`;
`old_sha256`, the SHA-256 (lowercase hex) of the file as it was read, null when it
did not exist; `sha256`, that of the content the edit writes (for `already`, the
file as it is); `base`, `{"rev","commit"}` with `--base`, else null. A caller can pass
`sha256` back as `--expect` for its next edit.

**The lock.** Every `--yes` takes one exclusive, blocking `flock(2)` per
repository, and everything that reads the spec files (the first evaluation, reading
and planning, writing, the second evaluation, an undo) happens while it is held. In
a git checkout the lock file is **`<git common dir>/ariadne.flock`** (`git rev-parse
--git-common-dir`, made absolute: the same file for every worktree of the
repository, also when the flake is a subdirectory); outside git it is
`$XDG_STATE_HOME/ariadne/locks/<sha256 hex of the flake's resolved path>.flock`.
The file is created when missing (mode 0600) and never removed. A tool that commits
or rebases the repository (nixctl) takes the same lock, the same way, for as long
as it changes files, so neither sees the other's half-done work. Cannot open it:
`cannot_lock`.

**Writers that do not lock.** Ariadne checks the bytes of each file, not only the
lock: a file is written only if it still has the `old_sha256` it was planned from,
and an undo puts a file back only if it is still byte for byte what Ariadne wrote
(a new file is removed and unregistered only then). A file someone else wrote,
created or removed meanwhile is left as they left it; the command exits 1 with
`failure` = `{"code":"graph_concurrent_edit","message","paths":[…],"cause"}`, `paths`
being those files (relative to the flake) and `cause` the failure that called for
the undo (`{code,message}`, or null when it was new errors, which `new_errors`
lists). The other files are undone as usual (`reverted: true`); before anything was
written, nothing is (`reverted: false`). The cache is then evaluated again (§1.1).
An edit interrupted (Ctrl-C, SIGTERM, SIGHUP) after writing and before its check
ends is undone the same way before the command exits.

**`--expect PATH=SHA256`** (repeatable; `PATH=absent` for a file that must not
exist; PATH relative to the flake, inside it): the caller says what it read. If any
such file is not that way, the command fails with `graph_stale` (exit 2, nothing
written) and `error.paths`, every stale path, sorted. Checked before the first
evaluation and again after it (with `--yes`, under the lock), and with `--base`
once more just before writing into the checkout. A malformed value, or one path
expected with two hashes: `graph_bad_expect`. Without `--yes` it is checked too.

**`--idempotent`**: an edit whose postcondition already holds in its file is not
`graph_noop` but status `already`, and is not written: `attach`/`off` of a name
already listed, `detach`/`on` of one not listed, `add` of an item in the file's
list, `remove` of one not in it, `unset` of a slot the file does not give, and
`set` of a slot the file already gives that value (the same TOML value: `true` is
not `1`), the same for one key of a map (`unset` of a key the map does not have), `new-set` of a set that exists (with no DESCRIPTION, or the one it has),
`rm-set` of one that does not, `describe` to the text the file has, `take` of a role the
file takes and `untake` of one it does not. An `already` edit exits 0, writes nothing and does not evaluate again
(`created` is false: a missing file stays missing). The other checks (unknown names,
scope, Nix, `graph_owned_in_use`) still fail. Without the flag nothing changes
(`set` to the value it has still writes the same bytes, status `changed`).

**`--base REV`**: the edit is checked against a clean checkout of REV instead of the
working tree, so uncommitted changes elsewhere neither break nor excuse it. Ariadne
makes a temporary git worktree at REV's commit (detached, under the system's
temporary directory, `ariadne-base-*`, with git hooks off), evaluates the graph
there, plans the edits on REV's files (`diff` and `old_sha256` are relative to
REV), and without `--yes` stops there. With `--yes` (under the lock) it writes the
edits in the temporary checkout (new files registered there), evaluates once more,
and undoes nothing in the main checkout if that fails or adds errors (`reverted:
true`, exit 1). If the check passes, each touched file is written into the main
checkout **only if it is byte for byte as at REV** (`old_sha256`; absent at REV
means absent here): if any is not (uncommitted changes to that file, or someone
writing it), nothing is written and `failure` is `graph_concurrent_edit` with those
`paths` (`cause` null, `written` and `reverted` false, exit 1); writing REV's
content plus the edits would undo those changes. New files are registered in the
main checkout too. The temporary worktree is always removed (`git worktree remove
--force`, its directory deleted, `git worktree prune`), also on an error, Ctrl-C,
SIGTERM or SIGHUP (a second signal waits until the cleanup is done); only SIGKILL
can leave one behind, which `git worktree prune` clears once its directory is gone.
Not a git checkout: `graph_base_needs_git`; REV is not a commit: `graph_bad_base`;
the worktree cannot be made: `graph_base_failed`. `--expect` is about the main
checkout (what the caller read). The result's `new_errors`, `fixed_errors` and
`new_warnings` compare REV with REV plus the edits.

**Batches.** `ariadne spec batch [--yes] [--expect PATH=SHA256…] [--base REV]
[--idempotent] [--json]` reads from stdin a JSON array of edits, `[{"op", "target",
"args": [str…], "here"?}]` (`here`: the scope warning's `--here` for that edit, below;
other keys, such as a `label`, are ignored), or an object
`{"edits": [...], "expect": {"PATH": "SHA256" or null}}` (null or `"absent"`: must
not exist), whose `expect` joins `--expect` (the same path with two hashes:
`graph_batch_invalid`, index null; a bad `expect`: the same). `op` is one of the thirteen above and `args` are its arguments as strings,
exactly as on the command line (`set`: `["P.S", "VALUE"]` with VALUE a TOML
literal; `unset`: `["P.S"]`; `add`/`remove`: `["P.S", "ITEM"]`; `attach`,
`detach`, `off`, `on`: `["NODE"]`; `set`/`unset` of one key of a map: `["P.S.KEY",
"VALUE"]`/`["P.S.KEY"]`; `new-set`: `[]` or `["DESCRIPTION"]`; `rm-set`:
`[]`; `describe`: `["TEXT"]`; `take`/`untake`: `["SET", "ROLE"]`). The edits are planned in order, each on the
files as the edits before it left them (several may touch the same file), with
the same checks as the single op: a set an earlier edit created can be attached,
described or detached, `rm-set` sees only the uses the earlier edits left (a batch can
detach a set everywhere and remove it), and `take` sees the attaches before it. So one
batch can create, wire and delete sets; an error carries the single op's fields
(`used_in`, say) beside `index`. **Any edit that fails, including one that is a
noop given the earlier ones** (say, the same `add` twice), fails the whole batch:
nothing is written and the command exits 2 with
`{"schema":2,"op":"batch","error":{"code","message","index"}}`, `index` being
the edit's place in the array (0-based; `null` when stdin is not a JSON array,
code `graph_batch_invalid`, which also covers a bad op, target or argument list).
A noop is refused rather than skipped because it means the caller's picture of
the files is out of date; with `--idempotent` it is status `already` and the batch
goes on. Any other failure of a batch (`graph_stale`, `graph_bad_base`, an
evaluation that fails before anything is written…) is the same document with
`index: null` and the error's own fields.

Without `--yes` nothing is written. Otherwise the whole batch runs under the
repository's lock: evaluate, plan, write every file (new files and directories
created and registered as above), evaluate **once**, and if that fails or any
machine has an error it did not have before, every file is put back byte for
byte, new files are unregistered and removed with the directories made for them,
and the command exits 1; the single op's rules for foreign writers, `--expect`
and `--base` apply to every file. Output:
`{"schema":2,"op":"batch","count":N,"files":[{"file","created","deleted","diff","old_sha256","sha256"}],
"statuses":[…],"base","written","reverted","failure","new_errors","fixed_errors","new_warnings","warnings","ops"}`, one
entry and one unified diff per file in the order the batch first touches them,
covering all of its changes; a file whose edits cancel out is not listed (and not
written): `new-set S` then `rm-set S`, say, or `rm-set` then `new-set` that gives the
same bytes. `deleted` is true for a file the batch removes (its `sha256` null). `statuses` has one entry per edit, in order: `"changed"`, or `"already"`
(only with `--idempotent`). An empty batch, or one whose edits all cancel out, writes nothing and
does not evaluate again (`written: false`, `reverted: false`).

**Scope of an edit (`graph_wide_effect`).** A shared file changes every machine that
reads it. `spec` (and each edit of `spec batch`) says which **destinations** an edit
changes and warns when there are two or more. A destination is `host:H` (the machine's
system and everything its host file gives its users) or `user:U@H` (what U brings
themselves on H). A user whose result changes through a set the host's own tree
reaches counts under `host:H`; a host whose only change is in its errors or warnings
counts with the users that change on it (a user's errors are reported on the host).
It is computed only for the **narrowing** ops on the two shared kinds of file:

| Target | Ops |
|---|---|
| `set:S` | `off`, `detach`, `unset`, `remove` |
| `user:U` (read on every host that has U) | `off`, `detach`, `unset`, `remove` |
| `host:H` | `untake` (a role is read by other machines, §2.7: releasing one changes them) |

`host:H` and `user:U@H` are one destination each and never warn otherwise; additive ops
(`set`, `add`, `attach`, `on`, `new-set`, `take`) and `describe` (no destination reads a
description) never warn. `rm-set` never warns either: it is refused while anything uses,
cuts or takes the set, so on its own it changes no destination (and costs no
evaluation); the edits that free the set (`detach` on `set:T` or `user:U`, `untake`) are
the ones that warn where they reach further.

**Computed by the compiler.** "Changes" is never guessed: Ariadne evaluates the graph
with the edit applied and compares it with the graph the edit was planned on, with the
diff of §1.7; `affects` is every destination with a change entry there (nodes on or
off, values, roles, errors, warnings, legacy debt). The evaluation happens in a
**scratch checkout**, never in the caller's files: a temporary git worktree (as for
`--base`, removed the same way on every way out) of the working tree as it is (HEAD
plus every change Git sees: staged, unstaged and intent-to-add files), or of REV with
`--base REV`. Each edit of a batch is applied alone on the state the batch was planned
on. When the scratch checkout cannot be made (not a git checkout, no commit yet) or
the edit alone does not evaluate, there is no warning (the edit's own check reports a
broken build).

**Alternatives** are edits in `spec`'s own op format (ready for `spec batch`) in an
affected destination's **own** file: `off NODE` there for `off`/`detach`, and for
`unset`/`remove`, `set P.S VALUE` there with VALUE the TOML literal of the value the
evaluated graph gives the slot (for a user-scope slot under `host:H`, one `set` per
user on H whose value changes); for a `keys` map, one `set P.S.KEY VALUE` per key whose
value changes (the whole map when a changed key is not a bare key), and none when a
key goes away. `untake` has none (who holds a role is a fact about
several machines, not one file's): each affected destination is `unmatched` with
`unverified`. A small Python model of reachability may only
**propose** cuts (and leave out one it knows would switch off more); every alternative
listed has been **verified**: the graph evaluated with it changes that destination
exactly as the edit does there (the same nodes on and off, values from and to, roles,
error codes, warning counts and debt; not the same files, by design) and changes no
other destination. With `--here TARGET` (`host:H` or `user:U@H`, the destination the
caller is on; in a batch, an entry's optional `"here"`) only the alternatives for
`here` are proposed and verified ("do it only here"): for `user:U@H` that includes the
host's edit when the host brings the set, for `host:H` every edit on that machine.
Without it, the alternatives for every destination. A `here` that is not a
destination: `graph_bad_here` (in a batch, `graph_batch_invalid` with its index).

The warning, in the result's `warnings` (always present in a `spec` or `spec batch`
result, `[]` when there is none; a batch: one per edit, with its `index`):

```json
{"code": "graph_wide_effect", "op": {"op", "target", "args"}, "here": "host:H" | null,
 "affects": ["host:desktop", "user:alice@laptop"],
 "alternative": [{"op": "off", "target": "user:alice@laptop", "args": ["tui"]}],
 "unmatched": [{"target": "host:desktop", "reason": "union"}],
 "message_key": "scope.graph_wide_effect", "params": {"op", "target", "what", "n", "affects", "here"},
 "message": "…", "index": 0}
```

- `affects`: every destination whose result changes, sorted.
- `alternative`: the verified edits, sorted by destination.
- `unmatched`: affected destinations (only `here`'s with `--here`) with no such edit,
  and why (`reason`, English): `union` (a `union` list cannot lose an item from a nearer
  file: every layer adds), `keys` (a `keys` map cannot lose a key from a nearer file), `unpredictable` (the slot would be left without a value, or
  in a conflict), `user_scope` (the cut would be a user's cut of a node without a home
  half, which `spec` refuses), `not_equal` (the model knows the cut would also switch
  off what arrives by another path), `unverified` (no edit the compiler confirms: the
  proposed one changes something else, or does not evaluate, or there was nothing to
  propose).
- `message_key`/`params` name the text in the CLI's catalogs (`scope.json`); `message`
  is it in the current language. Without `--json` it is printed as a warning line.

**Cost** (evaluations of the graph, each one `nix eval`, beyond the edit's own): one
for the edit (none for a single `spec --yes` that was written: its check is that
graph), then one per **round** of alternatives (none for `untake`). Alternatives on different machines are
verified in one round (an edit in a host's or a user@host's own file reaches only that
machine); a machine with several alternatives (its host and a user on it) needs one
round each, and one that holds a role (whose values other machines read) is verified
alone. A round whose result cannot be attributed (it changes a machine outside the
round, role holders or the sets) is evaluated again one alternative at a time. With
`--here` there is at most one machine, so usually one round. Edits that are not
narrowing ops of the table cost nothing.

It is a warning: without `--yes` it comes with the diff, and `--yes` still writes (the
caller decides; nixctl asks first); an edit that is undone has no warning. Who owns a
set (to ask them) is not in the graph yet; when it is, the warning gains `owners`.

### 1.5 Editing TOML (`ariadne/tomledit.py`)

Spec files are small and hand-written, so edits keep their comments and layout:
a replaced one-line value keeps its trailing comment, a list written one item per
line (`key = [`, an item a line, `]`) stays so when its items change (the lines of
the items it keeps, with their comments, stay as they are but for the comma; a
dropped item's line goes; a new item gets a line after the last one, in the list's
indentation; the last item keeps the old last item's trailing comma or its absence;
emptied, or keeping none of its items, it is written on one line), a new key goes
after the table's last key, a new top-level key stays above the first table (with a blank
line before it), a new table goes at the end, and a new `[P.S]` subtable (a map slot)
right after `[P]`'s own lines, with a blank line before it. Only bare keys, top-level,
`[table]` and `[table.sub]` (two bare keys); a map value is written as an inline table
on one line, `{ key = "value", other = 1 }` (`{}` when empty; a key that is not bare is
quoted). Every edit is checked: the new text is parsed and must equal the
old data with exactly that change (an empty table counts as absent), otherwise
`TomlEditError` and nothing is written (`graph_cannot_edit`). That check is what
protects files the line scanner misreads (dotted keys, inline tables, a
`[table]`-looking line inside a multi-line string).

### 1.6 Operations (`ariadne ops`, `ariadne/ops.py`)

An **op** is one `spec` edit in a canonical form, so that a tool that moves spec
changes between machines (nixctl, through Git) can record what was edited, replay
it and tell which edits get in each other's way. Ariadne owns the format; it never
commits or pushes.

**Format (version 1).** `{"v": 1, "op", "target", "args": [str…]}`: the shape `spec
batch` reads plus `v`, so an op can be fed back to `spec batch` as it is.

| Field | Canonical form |
|---|---|
| `v` | `1`, the op format's version. A reader refuses any other (`ops_version`); a new version is a new number, never a change of meaning within one. |
| `op` | one of the thirteen ops of §1.4 |
| `target` | `host:H`, `user:U`, `user:U@H` or `set:S`, as `spec` parses it (§1.4) |
| `args` | as in a batch: `set` `["P.S", VALUE]`, `unset` `["P.S"]`, `add`/`remove` `["P.S", ITEM]`, `attach`/`detach`/`off`/`on` `["NODE"]`, `new-set` `[]` or `[DESCRIPTION]`, `rm-set` `[]`, `describe` `[TEXT]`, `take`/`untake` `[SET, ROLE]` |

`P.S` is two bare keys. ITEM, NODE, TEXT, SET and ROLE stay the strings given (`add … 3`
adds the string `"3"`, as `spec` does); NODE, SET and ROLE may not be empty. An empty
DESCRIPTION is no description: `new-set` with `[""]` is `[]`, one spelling.

**The vocabulary grows within version 1.** `new-set`, `rm-set`, `describe`, `take` and
`untake` came after the first eight ops and kept `v: 1`: they only add names, and no op
changed meaning. A reader that does not know an op refuses it as `ops_invalid` (as it
refuses any malformed trailer), so a commit that carries one is `manual` for it (§1.6
`ops`): the tool moving it carries the diff instead, which is always safe, and nothing
is misread. A change of meaning, or of an existing op's arguments, would be version 2. VALUE is read as `spec` reads it (a TOML literal, else a
plain string) and written back as the one TOML literal the editor (§1.5) writes for
it: `fast`, `"fast"` and `'fast'` → `"fast"`; `[ 1,2 ]` → `[1, 2]`; `1.50` → `1.5`; `{a="x"}` → `{ a = "x" }` (an inline table, a whole map).
Parsing the canonical literal gives the same value, and canonicalizing it again
changes nothing. Values that are not booleans, numbers, strings, inline tables or lists
of them (dates) are refused (`ops_invalid`), as `spec` refuses to write them. `P.S.KEY`
(three bare keys, `set` and `unset` only) names one key of a map slot; an older reader
refuses it and inline tables as `ops_invalid`, so this too stays version 1 (a commit
with them is manual there).
Whether a set name or a role exists is the graph's question (`spec`), not the format's.

The **compact JSON** of an op is its keys in the order `v`, `op`, `target`, `args`,
no spaces (`separators=(",", ":")`), non-ASCII kept: always the same bytes, one line.

**`ops` in `spec` results.** Every `spec OP … --json` and `spec batch --json` result
(dry run or written) has `"ops": [op…]`: the edits it was given, canonical, in their
order, including edits of a batch that cancel out. A tool that commits the files
`spec --yes` wrote puts exactly these in the commit message.

**Trailers.** One Git trailer per op, in the commit message's trailer block (its last
paragraph, as `git interpret-trailers` reads it), in the order the ops were applied:

```
Ariadne-Op: {"v":1,"op":"set","target":"host:desktop","args":["engine.mode","\"fast\""]}
Ariadne-Op: {"v":1,"op":"attach","target":"set:studio","args":["base"]}
```

The value is the op's compact JSON; `v` in each line is the schema marker, so lines
of different versions can be told apart one by one.

**Files.** An op's file comes from its target with the compiler's fixed `files`
(§1.2, §2.2): `hosts/{host}/host.toml`, `users/{user}/user.toml`,
`users/{user}/on/{host}.toml`, `sets/{set}.toml`, relative to the flake. These four
patterns are the **spec files**; nothing else under `hosts/`, `users/` or `sets/`
(a `hardware.nix`, say) is one. A target with a `.` or `..` path segment or a
backslash in a name resolves to no file (`ops_invalid` when read from a trailer).

**Applying an op** to the text of its file (`ops.apply`) is what `spec` does to that
file, through the same editor, without the graph: no check of names, scopes or the
Nix spec, only of the file. Status `applied`, or `already` when the file has the
op's effect already (where `spec` says `graph_noop`; for `set` and `describe`, an equal
value, and the line is still rewritten as `spec` rewrites it). A file that cannot take it:
`ops_bad_file` (not TOML), `ops_not_a_list` (`add`/`remove`/`attach`/… on a value
that is not a list; `take`/`untake` on a `[take]` entry that is neither a string nor a
list of strings), `ops_cannot_edit` (§1.5 refuses: an inline `take = {…}`, a set name
that is not a bare key), `ops_set_exists` (`new-set` with a DESCRIPTION on a file that
has another one). The new ops:

- `new-set`: an absent file becomes `""`, or `description = "…"\n`; a file that exists
  (empty included) is `already` when there is no DESCRIPTION or it is the file's.
- `rm-set`: the file goes (its text is null); `already` when it is absent.
- `describe`: the top-level `description`, like `set` of a key; an empty TEXT removes it.
- `set`/`unset` of `P.S.KEY`: one key of the map at `P.S`, in its inline table or its
  `[P.S]` subtable (a new subtable when there is neither); `already` when the key has
  that value (or, for `unset`, is not there); the last key removed removes the slot;
  `ops_not_a_table` when `P.S` holds something that is not a map. A whole `set`/`unset`
  of `P.S` written as a `[P.S]` subtable replaces the subtable (`already`, and left in
  its form, when the map is equal).
- `take`/`untake`: `[take] SET` read as a list of roles (a string is one role); `take`
  appends ROLE, `untake` removes it, and the result is written back in one shape: one
  role a string, several a list, none no key.

Applied in order to a set of files, an absent file starts empty and stays absent if it
ends empty, as `spec batch` writes no file whose edits cancel out, unless `new-set` made
it (an empty set file is a file; `ops.apply_all` keeps it); after `rm-set` it is absent
again, and a later op on it starts over by that same rule.

**`ariadne ops REV [--json]`** and **`ariadne ops REV1..REV2 [--json]`** read Git only
(the flake's repository; the flake may be a subdirectory of it). REV is any commit;
a range is anything with `..` that `git rev-list` takes, listed oldest first
(`--topo-order`). Output:

```json
{"schema": 2, "op": "ops", "version": 1, "rev": "main..HEAD", "skipped": 0,
 "commits": [{"commit": "<sha>", "parents": ["<sha>"], "subject": "…", "merge": false,
              "files": ["hosts/desktop/host.toml"], "ops": [op…], "invalid": [],
              "manual": false, "differs": [], "replay_error": null}]}
```

- `files`: the spec files the commit changes against its first parent (none for a
  root commit: every spec file it has). `ops`: its trailers, read back and made
  canonical. `invalid`: trailers that cannot be read, `{"trailer", "code"}` with
  code `ops_invalid` or `ops_version`.
- `manual` is `true` when replaying `ops` on the parent's files (`ops.apply`, every
  file the ops or the commit touch) does **not** give the commit's files byte for
  byte, when a trailer is invalid, or when an op cannot be applied
  (`replay_error: {"code", "message", "index"}`); `differs` lists the files that end
  different. So a commit with spec changes and no trailers is manual, and so is one
  with trailers whose changes are not in it. `false`: the ops alone explain it.
- A **merge** (`merge: true`) is listed with its trailers and `manual: null`: it is
  not judged, its changes are its parents'.
- A commit with **no spec changes and no trailers** is not listed; `skipped` counts
  them. `ops REV` of such a commit gives `"commits": []`.

Text output: one line per commit (short hash, subject, `[manual]` or not), its ops
one per line. Errors (`--json`: the document of §1): `ops_not_a_repo`,
`ops_bad_revision`, `ops_git_failed`. A revision named `commutes` or `infer` is written
`refs/heads/commutes` (`refs/heads/infer`).

**Commutation.** `ops.commutes(a, b)` → `independent` | `same` | `clash`, from each
op's **key**: `(file, "P.S")` for `set`, `unset`, `add`, `remove` (`(file, "P.S.KEY")` for
one key of a map); `(file, "use")`
for `attach`, `detach`; `(file, "off")` for `off`, `on`; `(file, "description")` for
`describe`; `(file, "take.SET")` for `take`, `untake`; and `(file, "*")`, the file itself,
for `new-set` and `rm-set`. The rows below the line are those of the newer ops; they also
look at the set an op **names** (an `attach`/`detach`/`off`/`on` of `S` or `S/ROLE`, a
`take`/`untake` of `S`), since whether a set exists is part of what an op needs.

| `a` and `b` | Result |
|---|---|
| different keys (another file, another slot, `use` vs `off`) | `independent` |
| `add`/`remove` (or `attach`/`detach`, `off`/`on`) of different items | `independent` |
| the same op on the same item; `set` of the same canonical value; `unset` twice | `same` |
| `add x` vs `remove x`, `attach N` vs `detach N`, `off N` vs `on N` | `clash` |
| `set S a` vs `set S b` (canonical literals differ: `1` vs `1.0` too) | `clash` |
| `set` vs `unset` of the same slot | `clash` |
| `set` or `unset` vs `add`/`remove` on the same slot (a whole list against one item, `union` slots included) | `clash` |
| `set`/`unset` of `P.S.K1` vs of `P.S.K2` (two keys of one map) | `independent` |
| `set`/`unset` of `P.S` vs any op on `P.S.KEY` (a whole map against one of its keys) | `clash` |
| `take S R` vs `take S R`, `untake` twice; `describe` twice with the same TEXT | `same` |
| `take S R` vs `untake S R`; `describe a` vs `describe b` | `clash` |
| `take`/`untake` of different roles, or of another set's | `independent` |
| `new-set S` twice with the same arguments; `rm-set S` twice | `same` |
| `new-set S` vs `rm-set S`; `new-set S` twice with different arguments | `clash` |
| `new-set S` or `rm-set S` vs any other op on `sets/S.toml` | `clash` |
| `rm-set S` vs an op in another file that names `S` | `clash` |
| `new-set S` vs an op in another file that names `S` | `independent`, but the op **needs** it (below) |
| `new-set`/`rm-set` vs an op that neither is on `sets/S.toml` nor names `S` | `independent` |

- `independent`: in either order both take effect, neither becomes `already`, and
  the files end with the **same data**. The text is byte-identical too except where
  a new line lands: two edits that each add (or drop) a key, a table or a list item
  in the same file put them in the order they ran (`add x` then `add y` gives
  `["x", "y"]`, the other order `["y", "x"]`; a table emptied by one `unset` and
  created again by another op moves to the end).
- `same`: one effect; after either, the other is `already` and changes nothing.
- `clash`: the order decides, or one undoes the other. The last two rows are
  conservative: `unset S` vs `remove S x` end the same either way, but a whole value
  against one of its items is reported, not guessed.
- Commutation is about **files**, not about the graph: `user:U` vs `user:U@H` on the
  same slot, or a set vs a host, are different files and so `independent`, even
  though on that machine the nearer layer decides the value (§2.3). Whether the
  combined result is what a person wants is the graph's question (`explain`), not
  this one. The one exception is a set's existence: `rm-set S` clashes with an op that
  names S anywhere (one of them is refused in one of the orders), and an op that names S
  **needs** a `new-set S`: `ops.needs(a, b)` is true when `b` is `new-set S` and `a`
  names S or edits `sets/S.toml`. For the files they are independent (either order gives
  the same files), so the property above holds; `spec replay` uses `needs` to hold back
  an op whose set a held-back `new-set` would create (§1.9).

Replaying local ops onto another revision with these rules is `spec replay` (§1.9).

**`ariadne ops commutes [--json]`** reads a JSON array of two ops on stdin (`v` may
be left out; batch entries are ops) and prints the result, or with `--json`
`{"schema":2,"op":"commutes","version":1,"result","ops":[a,b],"keys":[[file,key],[file,key]],"needs":[bool,bool]}`
(`needs[0]`: the first needs the second; `needs[1]`: the other way round).
Bad input: `ops_invalid` / `ops_version`, exit 2.

**Inferring ops (`ariadne ops infer [--base REV] [--staged] [PATH…] [--json]`).** Most
spec changes carry no trailers (edited by hand, by a viewer, or by `spec` without its
`ops` kept), so `ops REV` calls them manual. `ops infer` works out the ops of a change
that is not committed yet, and says for each file whether they reproduce it exactly, so
a tool that commits (nixctl) can put them in trailers. It reads Git and the files only;
`ops.py`'s file step decides exactness, not a guess.

- **The two sides.** Before: REV's files (`--base`, default `HEAD`; any commit).
  After: the working tree, or with `--staged` the index (what the next commit gets).
  Without PATH, every **changed spec file** (§1.6 Files): for the working tree, tracked
  changes, deletions, intent-to-add files and untracked files Git does not ignore; for
  the index, what `git diff --cached REV` lists (an intent-to-add file has nothing staged
  and is not listed). PATH (relative to the flake, repeatable) limits it to those files,
  changed or not; a PATH that is not a spec file: `ops_bad_path`. The flake may be a
  subdirectory of the repository. A file's target is the inverse of its file pattern
  (`hosts/H/host.toml` → `host:H`, `users/U/on/H.toml` → `user:U@H`…); a path no target
  names (a user name with `@`, a `.` or `..` segment) is `no_target`.
- **Output** (`--json`), files sorted by path:

```json
{"schema": 2, "op": "infer", "version": 1, "base": {"rev": "HEAD", "commit": "<sha>"},
 "files": [{"file": "sets/studio.toml", "ops": [op…], "exact": true, "reason": null},
           {"file": "hosts/desktop/host.toml", "ops": [op…], "exact": false,
            "reason": {"code": "format", "message": "…"}}],
 "ops": [op…]}
```

  `exact` is true when applying the file's `ops` in order with `ops.apply` (§1.6, the
  file step of `spec`) to REV's bytes gives the after bytes exactly (absent stays
  absent); an unchanged file is exact with `ops: []`. The top-level `ops` are those of
  the exact files only, file after file: a commit of exactly those files with these
  ops as trailers is `manual: false` for `ops REV`. For a file that is not exact,
  `ops` are what could be inferred (informative; none for `deleted`, `bad_file`,
  `no_target`) and `reason` is the first that applies, `{code, message}`:

| `code` | The change |
|---|---|
| `deleted` | a host or user file is gone (only `rm-set` removes a file, a set's) |
| `bad_file` | a side is not UTF-8 TOML |
| `no_target` | no target has this file |
| `frame` | a frame key no op writes changed: `users`, `roles`, `from`, a `description` outside a set file, a `take` outside a host file… |
| `shape` | a change ops cannot write: `use`/`off` not a list of strings, a top-level key that is neither a frame key nor a table, a value that is not a boolean, number, string, inline table or list of them (a date), a quoted key (also a map key) |
| `reorder` | a list kept its items in another order, or (`use`/`off`) its new order cannot be reached by appending and removing |
| `cannot_apply` | an inferred op cannot be applied to REV's file (`ops_cannot_edit`…) |
| `data` | replaying gives other data: an explicit empty `use = []`/`off = []`, an empty new host or user file, `description = ""` (an empty TEXT removes the key) |
| `format` | replaying gives the same data but other bytes: comments, spacing, blank lines, the order of keys or tables, a list written in another layout (a one-line list now one item per line, a new item in the middle of its lines) |

- **How a file's ops are found** (from the data of both sides, `tomllib`): a set file
  that is new starts with `new-set S`, with its `description` when that is the file's
  first key (otherwise the description comes as a `describe` at its place); a set file
  that is gone is `rm-set S` alone, which is exact. Then `use` items
  added → `attach`, removed → `detach`; `off` added → `off`, removed → `on`; in a set
  file, a `description` added or changed → `describe S TEXT`, removed → `describe S ""`
  (these three keys in the order the after file has them; in each list the additions
  first, so a list never empties on the way). Then each table: first those the after
  file drops, then the after file's tables in its order. A host file's `[take]` gives,
  per set in its order, `take` for each role gained and then `untake` for each lost
  (roles as lists, a string being one; exact when the after file writes each entry in
  the one shape `take` writes, else `format`). A primitive table, each slot in its
  order: a value removed → `unset` (after the table's other edits, so the table keeps
  its place); a map that keeps keys, or a new one the after file writes as a `[P.S]`
  subtable → `set P.S.KEY` for each key gained or changed, in its order, then `unset
  P.S.KEY` for each lost (a new map written inline, `{}`, or a map against another kind
  of value → one whole `set`); a list of strings that only gained or lost items, the gained ones at the
  end in order → `add` each, then `remove` each (items commute where a whole value does
  not); any other new or changed value → `set` with its canonical literal (a list whose
  new items are not at the end, or not strings, is set whole; `1` → `1.0` is a change).
  Items keep their list order; values are compared type for type.
- Text output: per file, `PATH  [exact]` or `PATH  [not exact: reason]`, then its ops,
  one per line; with nothing changed, one line saying so. Errors: `ops_not_a_repo`,
  `ops_bad_revision`, `ops_bad_path`, `ops_git_failed`; PATH, `--base` or `--staged`
  with `ops REV`: `ops_invalid_arguments`. A revision named `infer` is written
  `refs/heads/infer`.

### 1.7 What a change does (`diff`)

`ariadne diff --graphs BEFORE AFTER [--host H] [--json]` compares two graph documents
(§1.2, each read and checked like an evaluated one: unreadable file `diff_unreadable`,
wrong shape or schema `graph_invalid`) and says what changes **per destination**,
each host and each `user@host`, and at the top level. It never evaluates or writes
anything, and exits 0 whether or not something changes. `--host H` keeps only `H` and
its users (`graph_unknown_host` if neither document has it); the top level is always
whole. The diff is a pure function of the two documents (`ariadne/diff.py`, `diff(before,
after, host=None)`), so a tool that already holds both graphs (nixctl, before applying
changes it received) gets the same answer.

**Revisions.** `ariadne diff REV1 [REV2] [--host H] [--json]` compares revisions of the
flake instead (either form, not both; neither, or more than two revisions, is a usage
error, exit 2). REV1 is before; after is REV2, or without it the **working tree** as it
is on disk (uncommitted edits included; evaluated like `graph`, so it refreshes
`cache_dir/graph.json`, §1.1). Each revision is resolved in the flake's repository with
`git rev-parse --verify REV^{commit}` (not a commit: `diff_unknown_rev`; not a git
checkout: `graph_base_needs_git`) and evaluated in a temporary worktree of that commit,
made and removed as for `spec --base` (§1.4); a graph that does not evaluate there is
`graph_eval_failed` naming the revision. A revision's graph never touches
`cache_dir/graph.json`; it is kept instead in a **per-revision cache**,
`cache_dir/rev/<schema>/<commit>-<lock>.json` (`$XDG_CACHE_HOME/ariadne/rev/2/…`), with
`<commit>` the full hash and `<lock>` the first 16 hex digits of the SHA-256 of the
flake's `flake.lock` at that commit (`nolock` without one): a commit fixes its files,
and the lock in the key says what else the graph depends on. A hit is read and checked
like an evaluated graph; an entry that does not parse or check is removed and the
revision evaluated again. Entries are written atomically (temporary file and rename),
the 64 newest are kept, and one that cannot be written does not fail the command. The
working tree is never cached (it has no commit).

[diff.schema.json](diff.schema.json) is its JSON Schema (closed, like the graph's):

```json
{
  "schema": 2, "host": null, "empty": false,
  "destinations": {"added": ["server", "alice@server"], "removed": []},
  "catalog": {"added": [{"name": "ghostty", "kind": "program"}], "removed": []},
  "sets": {"added": [], "removed": ["old"],
           "changed": [{"set": "studio", "use": {"added": ["ghostty"], "removed": []},
                        "off": {"added": [], "removed": []}, "roles": {"added": [], "removed": []}}]},
  "roles": [{"set": "watch", "role": "server", "added": ["desktop"], "removed": ["laptop"]}],
  "legacy_debt": {"from": 14, "to": 9, "nodes": [{"node": "desktop-local", "from": 14, "to": 9}]},
  "revs": {"before": {"rev": "main", "commit": "<sha>"}, "after": {"rev": null, "commit": null}},
  "changes": [{
    "target": "alice@desktop", "host": "desktop", "user": "alice",
    "on": [], "off": [{"node": "tui", "kind": "primitive", "via": ["studio", "base", "tui"],
                       "file": "hosts/desktop/host.toml", "cut_by": ["sets/base.toml"]}],
    "values": [{"slot": "tui.theme", "from": "dark", "to": "light",
                "before": [{"level": 0, "kind": "default", "file": null}],
                "after": [{"level": 2, "kind": "nix", "file": "spec.nix", "attr": "users.alice.tui.theme", "line": 7}]}],
    "roles": {"gained": [], "lost": []},
    "errors": {"new": [], "fixed": []}, "warnings": {"new": [], "fixed": []},
    "legacy_debt": null
  }]
}
```

- `schema` is the graph's number (the CLI's own documents carry it, §1.2). `empty`:
  nothing below changes. `host`: the `--host` given, or null. `revs`: null with
  `--graphs`; with revisions, `before` and `after`, each `{"rev", "commit"}` as given
  and resolved (both null for the working tree). The text then starts with
  `REV1 (commit) → REV2 (commit)` or `→ the working tree`.
- `changes`: one entry per destination that exists in both documents and changes,
  sorted by host, the host before its users, users by name. `target` is `H` or `U@H`.
- `on` / `off`: nodes in `active` (§1.2) after and not before / before and not after,
  sorted by name. `via` and `file` are the path that now reaches the node (`on`) or
  that reached it (`off`), from the `tree` of the side that has it; `cut_by` the files
  whose `off` stops a path to it on the other side (an `off` node: what cuts it now;
  an `on` node: what cut it before), sorted. A node turned on or off does not also
  list its values: only slots both sides resolve are compared.
- `values`: each `primitive.slot` whose value (or whether it is defined: an undefined
  value reads as null) differs, sorted by slot. `before` / `after` are the winning
  layers on each side (one, or every adding layer of a `union` slot, or every layer
  that decides a key of a `keys` map), each `{level,
  kind, file}` with `file` the source's `path` (null for a default) and, when the
  source carries them, `attr`, `line`, `set`, `role`.
- `roles` (per destination, hosts only): `{set, role}` the host holds now and did not
  (`gained`) or no longer holds (`lost`). `errors` / `warnings` (hosts only; a user's
  errors are their host's): `new` and `fixed`, compared as multisets by `(code, file,
  message)`, so the same error twice counts twice. `legacy_debt`: `{from, to}`, the
  debt of the legacy nodes on there, or null when it does not change.
- Top level: `destinations` added and removed (hosts and `user@host`, in the order of
  `changes`); `catalog` entries added and removed (`{name, kind}`, by name); `sets`
  added, removed and `changed` (what moved in their `use`, `off` and declared `roles`);
  `roles` (from the top-level `roles`): each `{set, role}` whose holders change, with
  the hosts `added` and `removed`; `legacy_debt`: the sum of the catalog's legacy debt
  and each legacy node whose debt moves, or null.
- **Properties** (`tests/test_diff.py`): a document against itself is empty; swapping
  the arguments swaps every pair (`on`/`off`, `from`/`to`, `before`/`after`,
  `gained`/`lost`, `new`/`fixed`, `added`/`removed`) and nothing else; the order of
  any list in the inputs does not change the output; the inputs are not modified.

Without `--json` the text starts with a summary grouped by what changes, one line per
node, slot or role with every destination it touches ("removes ghostty on desktop and
laptop"), then the details per destination (`+` on, `-` off, `~` a value with the
source on each side, `!` a new error, `✓` a fixed one), then sets, role holders and
legacy debt. Messages: `ariadne/i18n/<lang>/diff.json`.

### 1.8 Commands and delegation (`ariadne commands`)

`ariadne commands [--json]` says what this CLI is, so a front end can hand it
everything it owns without keeping a list of its own:

```json
{"schema": 2, "version": "0.1.0",
 "commands": ["graph", "check", "uses", "disconnected", "explain", "spec", "ops", "diff", "commands"],
 "spec_ops": ["set", "unset", "add", "remove", "attach", "detach", "off", "on",
              "new-set", "rm-set", "describe", "take", "untake"],
 "cache": {"graph": "/…/.cache/ariadne/graph.json", "rev": "/…/.cache/ariadne/rev/2"}}
```

- `schema`: the contract the listed commands follow, the number of §1.2 (their JSON
  documents and errors carry it). Within one number a command is never removed and
  never changes meaning; commands may be added. `version`: the package's version,
  informative only.
- `commands`: every subcommand, in the order of the CLI's help, `commands` included.
  Without `--json`, one per line.
- `spec_ops`: the edit ops `spec` and `spec batch` take (§1.4), which are also the ops of
  §1.6, in that order. Within one schema the list only grows, so a front end tells what
  this Ariadne can edit by looking here (a viewer offers "new collection" only when
  `new-set` is listed) instead of comparing versions.
- `cache`: absolute paths, from `$XDG_CACHE_HOME` as this process sees it: `graph`, the
  watchable graph cache (§1.1); `rev`, the per-revision cache of `diff` (§1.7). This
  command creates neither.

**The delegation contract.** A front end that wraps Ariadne (nixctl: `nixctl graph …`)
asks `ariadne commands --json` (it may keep the answer for as long as the same
`ariadne` executable is installed) and, for a command in `commands`, runs
`ariadne [--lang L] --flake PATH <command> <arguments…>` with the user's arguments
**verbatim**: it does not parse, check or rewrite them, and it passes stdin, stdout,
stderr and the exit code through unchanged (`--json` documents, errors and exit codes
are this SPEC's). It refuses a `schema` it does not know, as readers of the graph do
(§1.2). A command not in the list is not Ariadne's: the front end handles it or says it
does not exist. Watchers find the graph at `cache.graph` rather than building the path
themselves.

### 1.9 Replaying ops onto a revision (`spec replay`)

`ariadne spec replay --onto REV [--yes] [--expect PATH=SHA256…] [--json]` moves a
machine's own spec edits onto a revision that has others (nixctl's rebase), as ops
(§1.6) rather than as text. Stdin:

```json
{"local": [op…], "upstream": [op…]}
```

`local`: the ops to replay, in order (the caller takes them from `ariadne ops
BASE..HEAD`); `upstream`: the ops REV has that the local ones did not see (`ariadne ops
BASE..REV`), used only to detect clashes; it may be left out. Ops in the format of §1.6
(`v` may be left out). Not that document: `replay_invalid` (`error.list` and
`error.index` name the op, null for the document); an op of another version:
`ops_version`. Exit 2 either way, nothing done.

REV's files are checked out in a temporary git worktree exactly as for `--base` (§1.4:
detached, hooks off, removed on every way out; `graph_bad_base`,
`graph_base_needs_git`, `graph_base_failed`) and REV's graph is evaluated there. Each
local op is then planned in order, on the files as the ops applied before it left them,
the way `spec batch --idempotent` plans an edit (the same checks and the same file
step), and gets one **status**, the first that holds:

| Status | When | Applied |
|---|---|---|
| `already` | the files already have its effect (the `--idempotent` rule of §1.4) | no: nothing to do |
| `clash` | it clashes (`ops.commutes`, §1.6) with an op of `upstream`, or is not `independent` of an earlier local op that was not applied (`clash` or `precondition`), or **needs** one (`ops.needs`: a held-back `new-set S` and an op that names S) | no: it is **pending** |
| `precondition` | `spec` refuses it at REV: the target, the slot or the node is gone, the scope, the Nix spec, or the file cannot take it (`error`: the code and message `spec` gives, such as `graph_unknown_host`, `graph_unknown_slot`, `graph_unknown_node`, `graph_cannot_edit`; for the set ops `graph_set_exists`, `graph_set_in_use`, `graph_unknown_set`, `graph_unknown_role`, `graph_role_unreached`) | no |
| `applied` | otherwise | yes |

An op that is not applied blocks no other, except the later local ops that depend on it
(moving them before it would change their order, or they need the set it creates: a
local `new-set S` held back holds the `attach host:H S` and the `take host:H S R` that
follow it). A `new-set S` that upstream made the same way is `already` at REV and holds
nothing; one upstream made with another description is a clash. Local ops that commute with every
upstream op give, replayed over REV, files with the **same data** as applying them
before upstream (the text may differ only where a new line lands, §1.6), and replaying
the result again changes no data.

**One evaluation at the end.** The files the applied ops change are written in the
temporary checkout and the graph is evaluated once; if that fails or any machine has an
error REV's graph did not have, they are undone there (`reverted: true`), nothing is
written anywhere and the command exits 1. This happens with and without `--yes`, so a
dry run says whether the result builds. When no op changes a file, there is no second
evaluation (`checked: false`).

**Without `--yes`** nothing is written outside the temporary checkout. **With `--yes`**,
under the repository's lock (§1.4) for the whole command, and if the check passed, every
touched file is written into the main checkout only if it is byte for byte as at REV;
otherwise nothing is written and `failure` is `graph_concurrent_edit` with those
`paths` (exit 1), as with `--base`. New files are registered with `git add
--intent-to-add`, and the cache is then the main checkout's graph. `--expect` is about
the main checkout, checked before anything and again before writing. Every evaluation
reads the reference lock (§1). Ariadne never commits: the caller commits the files
with one `Ariadne-Op` trailer per op of `ops`.

Output (`--json`):

```json
{"schema": 2, "op": "replay", "onto": {"rev": "origin/main", "commit": "<sha>"}, "count": 3,
 "results": [
   {"index": 0, "op": {"v":1,"op":"add","target":"set:studio","args":["engine.extra","inkscape"]},
    "status": "applied", "clash": null, "error": null},
   {"index": 1, "op": {"v":1,"op":"unset","target":"host:laptop","args":["engine.access"]},
    "status": "clash", "error": null,
    "clash": {"with": "upstream", "index": 0,
              "op": {"v":1,"op":"set","target":"host:laptop","args":["engine.access","true"]}}},
   {"index": 2, "op": {"v":1,"op":"attach","target":"host:gone","args":["base"]},
    "status": "precondition", "clash": null,
    "error": {"code": "graph_unknown_host", "message": "…"}}],
 "statuses": ["applied", "clash", "precondition"],
 "pending": [{"v":1,"op":"unset","target":"host:laptop","args":["engine.access"]}],
 "files": [{"file": "sets/studio.toml", "created": false, "deleted": false, "diff": "…", "old_sha256": "…", "sha256": "…"}],
 "checked": true, "written": false, "reverted": false, "failure": null,
 "new_errors": [], "fixed_errors": 0, "new_warnings": [],
 "ops": [{"v":1,"op":"add","target":"set:studio","args":["engine.extra","inkscape"]}]}
```

- `results`: one per local op, in order. `clash.with` is `upstream` or `local`, and
  `clash.index` the op's place in that list.
- `pending`: the `clash` ops, in order, for the caller to ask about (a person decides,
  then edits with `spec`). `ops`: the `applied` ops, canonical, in order: what the
  commit records.
- `files`: as in `spec batch` (§1.4), relative to REV (`old_sha256` is REV's file).
- `written`, `reverted`, `failure`, `new_errors`, `fixed_errors`, `new_warnings`: as in
  `spec batch`, comparing REV with REV plus the applied ops; `written` is true only with
  `--yes` once the main checkout has the files.

Exit 0 when nothing failed, even with pending or `precondition` ops (they are in the
document, not errors of the command); 1 when `reverted` or `failure`; 2 for errors that
stop it before anything is planned, as `{"schema":2,"op":"replay","error":{…}}`. Without
`--json`: the revision, one line per op with its status (and what it clashes with, or
why it was refused), the diffs, and the outcome. It is part of `spec`, so a front end
that delegates `spec` (§1.8) delegates it too.

## 2. Configuration compiler (`nix/compiler`)

Design and philosophy, which every change must follow: [DESIGN.md](DESIGN.md)
(in Spanish: [DESIGN.es.md](DESIGN.es.md)).

The compiler turns a flake's primitives and spec files into NixOS and Home
Manager modules and into the graph of §1. A flake is one *instance*: it says
which primitives it has and keeps their spec files; the rules, the checks and
their tests live here.

### 2.1 Use

```nix
c = ariadne.lib.compiler {
  lib = nixpkgs.lib;
  root = ./.;                 # where the spec files are
  primitives = [ ./modules/services/engine ./modules/programs/tui ];
  namespace = "my";           # options: my.<primitive>.<slot>   (default "ariadne")
  language = "es";            # messages; "en" by default, unknown → "en"
  inputs = { inherit (inputs) ags; };   # optional: flake inputs halves may use
  conformance = { modules = [ ./modules ]; pending = ./pending.toml; };  # optional
  spec = ./spec.nix;          # optional: the spec in Nix too (§2.6)
};
# NixOS:         modules = [ (c.nixos "desktop") … ];
# Home Manager:  modules = [ (c.home "desktop" "alice") … ];
# For the CLI:   ariadne.graph = c.graph [ "desktop" "laptop" ];
```

Also exported, for tests and tools: `catalog`, `declare`, `load`, `diagnose`
(pure, never throws; its optional `spec` is the Nix spec, §2.6, and its optional
`others = { <host> = <host spec>; }` is every host for roles, §2.7, by default read
from `root` and the Nix spec), `resolve` (throws every error at once), `validateCatalog`,
`wrap`, `nixosModule`, `homeModule`, `debtOf`, `legacyDebtOf`.

### 2.2 Declarations and files

One vocabulary: declarations and spec files always use these names.

A primitive is a directory: `default.nix` is `{ lib }: { name; kind;
description; slots; owns?; needs?; }`; `nixos.nix` and `home.nix` are its halves
(both optional); each owned node `<name>` has its halves in `<name>/nixos.nix`
and `<name>/home.nix`.

| Key | Values |
|---|---|
| `kind` | `fact`, `policy`, `package`, `program`, `service`, `setting`, `legacy` |
| `slots.<s>` | `{ scope; type; default?; merge?; description?; }` |
| `scope` | `host`, `user`, `user@host` |
| `merge` | `single` (default), `union` (lists only) or `keys` (attribute sets only: `attrsOf …`, `lazyAttrsOf …`, `attrs`) |
| `owns.<o>` | `{ kind = "fragment" \| "effect"; into?; description?; }` — node `<name>/<o>` |
| `needs` | primitives that must be on wherever this one is |
| `legacyOf` | only and always for `legacy`: the hosts it may be used on (a non-empty list) |
| `nixos`, `home` | only for `legacy`: the path of an existing module, instead of the directory's `nixos.nix` / `home.nix` |

**Legacy nodes.** `kind = "legacy"` brings an existing module (a whole
`configuration.nix`, or what is left of a host) into the graph as one node, for the
hosts in `legacyOf`, so it is visible, cuttable and counted as debt while primitives
are carved out of it. Its halves are `nixos.nix` / `home.nix` in its directory or the
`nixos` / `home` paths its declaration gives, e.g. `hosts/desktop/default.nix`:

```nix
{ lib }: { name = "desktop-local"; kind = "legacy"; legacyOf = [ "desktop" ]; nixos = ./config.nix; }
```

It is made of its halves and the other `.nix` files of its directory (not its
`default.nix`). It may have `needs` and `description`; slots, owned nodes, no half, a
half that is not an existing path, a missing or empty `legacyOf`, or `legacyOf` on
another kind are `legacy_shape` errors. Its halves switch like any primitive's (the
system half per host, the home half per user).

A primitive's system half is switched per host and its home half per user (the
graph's `level` is `host` when it has a system half). An owned node with a
system half needs an origin switched per host. A name may not
be `users`, `use`, `off`, `description`, `host`, `on`, `take`, `roles` or `from`, nor contain `/`; a set
may not be called like a primitive.

Spec files, under `root`:

| File | Frame keys | Slot scopes it may write | Level |
|---|---|---|---|
| `hosts/{host}/host.toml` | `users` (required), `use`, `off`, `take` | host | 2 |
| `users/{user}/user.toml` | `use`, `off` | user | 2 |
| `users/{user}/on/{host}.toml` | `use`, `off` | user, user@host | 3 |
| `sets/{set}.toml` | `use`, `off`, `description`, `roles`, `from` | all | 1 |

Every other key is a `[primitive]` table of slot values.

### 2.3 Rules

- **On is reachable.** A node is on for a host if it is reachable from the
  host file's `use`; for a user, from the host's `use` plus their own. Sets lead
  to what they `use`; a primitive leads to the nodes it owns. A set reached by
  two paths counts once.
- **Owned nodes come with their origin.** A node a primitive owns may not be named in
  a `use` (of any spec file, TOML or Nix, or of a role's part): that is
  `owned_in_use`, which names the origin to use instead, and the entry reaches
  nothing. `off` may name it (cut a fragment, keep its origin).
- **Cuts.** `off` removes nodes at any depth: a node is reached if at least one
  path to it passes no cut; a set's `off` applies only below that set; the
  host file's `off` also cuts what its users bring. A user may cut only nodes
  with a home half, and that cuts only their home half. Cutting something nothing brings warns.
  A node on whose `needs` is off is an error (`dependency`).
- **Requirements.** A node without a home half that only a user's own `use`
  brings is not switched on: it is an error until the host uses it. With a home
  half, the user's `use` turns that half on for them (the system half stays
  the host's). Values a
  user's own sets give to host-scope slots must match the host's (lists: every
  item present; `keys` maps: every key present with that value).
- **The nearest decides.** Defaults < sets < own file < the user's file for the
  machine. Among sets, a set beats the sets it contains; two sets that do not
  contain each other and disagree are a `conflict`, which any file or set above
  both settles. An own file deciding against its sets is a deviation (in the
  graph), not a warning. `union` lists add every layer's items.
- **Maps key by key** (`merge = "keys"`). Every layer adds its keys and, for each key,
  the nearest layer that gives it decides, with the rule above among the layers that
  give that key: a set beats the sets it contains, two sets that do not contain each
  other and give the key different values are a `conflict` on `P.S.KEY` (one error per
  such key; the other keys still resolve), and a file deciding a key against its sets
  is a deviation of that key. A file adding a key no set gives is not a deviation. An
  empty map adds nothing. **No layer removes a key** a farther one gives (as no layer
  removes a `union` item): to let a key be switched off, the primitive's value type
  has a value it reads as "none" (a nearer layer overrides the key with it); a map the
  nearest layer must decide whole is `merge = "single"`. `merge = "keys"` on a type
  that is not an attribute set is a `catalog` error.
- Every file is checked against the declared slots (unknown primitive, slot or
  node; a table that is not one; wrong type; wrong scope, saying which file it
  goes in). Sets are checked even when unused; each cycle is reported once. All
  errors are reported together.
- A required slot (no default) without a value is an error only where its
  primitive is on. Values for a primitive that is off warn (except in the user
  file, which travels with the user).
- **Visibility.** Halves may ask only for `config`, `options`, `lib`, `pkgs`,
  `modulesPath`, `utils` and `inputs`, which is the compiler's `inputs` argument
  (the flake inputs the instance chooses, `{ }` by default), never the
  specialArgs one; anything else (`host`, `username`, `osConfig`, any other
  specialArg) does not compile. They may not return `options`, `imports` or
  `config`; they are mounted under `mkIf` of their node being on. A legacy node's halves
  are exempt: they are mounted as they are (any argument the instance's `specialArgs`
  give, any `imports`, `options` or `config`), imported only where their node is on,
  so a cut legacy node mounts nothing.
- **Legacy hosts.** A legacy node on in a host not in its `legacyOf`, for the host or
  any of its users, is a `legacy_host` error in the file whose `use` brought it (cut it
  there, or add the host to `legacyOf`).
- **Single writer.** Values land in read-only options
  `<namespace>.<primitive>.<slot>`; NixOS also gets `<namespace>.host.users`, `<namespace>.host.name`
  (data, never to branch on),
  `<namespace>.on` and `<namespace>.users.<user>.{<primitive>.<slot>, on}`, Home
  Manager `<namespace>.on` and `<namespace>.host.name`. Any other module writing them fails, `mkForce`
  included.
- **Analysis.** On each host, no `.nix` file of a primitive may name that host
  or a user it hosts (as a whole word, in code: `#` comments aside) or contain an
  absolute path under `/home/` (`modules/home/x` is not one). Legacy nodes are not
  analysed: they are per machine on purpose, and counted as debt instead.
- **Conformance** (when asked). Every `.nix` file under `conformance.modules` is
  part of a primitive or listed under `[pending]` in `conformance.pending` as
  `"<path>" = { kind, debt, since }` (`kind`: a primitive or owned kind, `glue` or
  `mixed`). `debt` = how often the file names `host` or `username` in code
  (comments and attribute paths aside). `since` = the date it was recorded
  (`YYYY-MM-DD`), which `check` turns into the entry's age: a count alone reads as a
  score, and a metric that does not apply to a file still yields zero (DESIGN §18).
  Unlisted files, a higher debt than recorded, a missing `since`, unknown kinds and
  stale entries are errors; a lower debt warns to record it. `debt = 0` is legal: it is
  a real measurement for a file that names no machine. Files of a legacy node need no entry, and `legacy` is not a pending
  kind. Each legacy node is recorded under `[legacy]` in the same file as
  `<node> = { debt }`, its debt being the lines of code of its files (lines with a
  letter, digit or `_` once `#` comments are cut: `{`, `];`, `{ ... }:` do not count);
  an unrecorded node, a higher debt than recorded and an entry for a node that is
  not legacy (or does not exist) are errors, a lower debt warns. Without
  `conformance`, a legacy node's debt is only shown (its catalog entry). The graph's
  `conformance` sums it up, with `pending_files` (each pending file, its kind and its
  `since`) so the CLI can print ages — a pure Nix evaluation cannot know today's date.
- **Disconnected nodes** (DESIGN §18). A node in the catalog that is in use on no machine
  of the graph and by no user of theirs. Disconnecting is not deleting: `use` drops it and
  its code and catalog entry stay, so it returns in one line. The decision is recorded
  under `[disconnected]` in the same file as `[pending]`, as
  `<node> = { since = "YYYY-MM-DD", why = "…" }`, `since` being the date the decision was
  recorded (a node that was never in use has no date it stopped, and what the clock needs is
  a date that can be checked); `ariadne disconnected` lists them all,
  declared or not, and `check` suggests `unused_node` only for the undeclared — a decision
  and an oversight look identical otherwise. A note naming a node that is in use is
  `stale_disconnected`; one naming a node the catalog does not have is
  `unknown_disconnected`. The graph's `disconnected` carries it, relative to the hosts the
  graph was built for.
- **Inputs a half asks for**. A half sees only the inputs the instance passed (`inputs`);
  asking for another is a `catalog` error naming the file, the input and where to add it.
  An access guarded with `or` is not a requirement; a name used both guarded and bare is.
  Only literal `inputs.<name>` accesses are seen, comments aside.

### 2.4 Messages

From `ariadne/i18n/<language>/compiler.json` and `compiler-<area>.json` (the Nix
source's are in `compiler-nix.json`), like the CLI's, so both
languages keep the same keys and placeholders (`tests/test_i18n.py`); every key
the compiler uses and every error code it emits must exist
(`tests/test_compiler.py`). A message reads `error[<code name>]: <text>`; the
code in the graph stays the English one.

### 2.5 Tests

`nix/compiler/tests` (run by `tools/test-compiler.sh` and the flake's
`checks.<system>.compiler`) returns the names of the failing tests. Exhaustive
where it can be: scope (every slot of every test primitive in each kind of
file, against a table written apart from the compiler), precedence over every
subset of layers (and, for a `keys` map, per key), and a cut at every node of a nested tree (against an
independent reachability oracle); the suite runs in each language. A fixture
repo (`nix/compiler/tests/repo`) covers files on disk → graph and modules, and
its graph is the CLI's fixture (`tools/make-graph-fixture.sh` →
`tests/fixtures/graph.json`); with `repo-roles` (TOML and Nix), `repo-keys` (`keys`
maps, TOML and Nix) and the legacy case it is listed in `nix/compiler/tests/graphs.nix`,
whose `fixtures` the script writes
(`tests/fixtures/graphs/`) and the suite checks are up to date. `tests/test_graph_schema.py`
validates them, and every graph of `graphs.nix` when `nix` is at hand, against
`docs/graph.schema.json` with a validator of its own (`tests/minischema.py`, the subset
the schema uses: no dependency). The Nix source (§2.6) is tested by property: one spec sent whole
to TOML, whole to Nix, to both, or split piece by piece (frame keys, slots, list items,
the keys of a `keys` map)
gives the same values, nodes, errors and deviations; conflicts are checked per kind of
file both ways round; `nix/compiler/tests/nix-only` is the fixture repo written only in
Nix, whose graph equals the TOML one but for the sources.

### 2.6 The spec in Nix

Anyone may write the spec in Nix instead of TOML, or split it between both. The
compiler's `spec` argument is an attrset, or a path to a `.nix` file that returns one
(or a function `{ lib }: { … }`), with the tree of the TOML files and their frame keys
unchanged:

```nix
{
  hosts.desktop = { users = [ "alice" ]; use = [ "studio" ]; off = [ "tui/aliases" ]; engine.x = 2; };
  users.alice = { use = [ "studio" ]; tui.theme = "light"; on.desktop.engine.extra = [ "gimp" ]; };
  sets.studio = { description = "…"; use = [ "engine" "base" ]; engine.extra = [ "gimp" ]; };
}
```

- `hosts.<H>` is `hosts/<H>/host.toml`, `users.<U>` is `users/<U>/user.toml` (with
  `on.<H>` for `users/<U>/on/<H>.toml`), `sets.<S>` is `sets/<S>.toml`. Any other
  top-level key, or an entry that is not an attrset, is a `shape` error.
- **The same level.** An entry and its TOML file are one file: a host, a user or a set
  may live in either or in both; neither existing is the usual `missing`. A user the
  Nix host lists is hosted like one the TOML lists.
- **Merging.** Lists of names (`users`, `use`, `off`) and `union` slots join (union
  items are a set: their order is not part of the contract). A `single` slot both give
  with the same value is fine (two layers, the TOML one marked as winner); with
  different values it is `source_conflict`, the TOML value stays and only its layer
  is listed. A `keys` map joins key by key (each side its own layer, deciding its own
  keys); a key both give with different values is `source_conflict` on `P.S.KEY`, and
  then the TOML value of that key stays and the joined map is listed as the TOML layer. Two different `description`s of a set are `source_conflict` too.
- **Checks.** The Nix side of each file is checked like a file of that kind, on its
  own; its errors name the attribute and where it is written
  (`hosts.desktop (spec.nix:3): …`), a scope error says which attribute the slot goes
  in, and what fails a check does not join the TOML side (so it is reported once).
- **Where from.** Layers keep their source (§1.2: `nix`, or a set's `attr`), so
  `explain` shows the attribute and the line; positions come from Nix
  (`builtins.unsafeGetAttrPos`), relative to `root`.
- Slots stay read-only options: a value written in Nix goes through the compiler like
  any other, there is no `mkForce` door. The TOML stays the layer tools write (§1.4).

### 2.7 Roles between machines

Some values are about another machine: where the server of a group is, which hosts
may use it. A set declares **roles**; a host **takes** one; a slot **reads** its value
from whoever holds a role of the same set. Moving the server is one line.

```toml
# sets/watch.toml
use = ["viewer"]                       # the common part: every host that uses the set

[from.viewer]                          # what the common part reads from the roles
server = { role = "server" }                          # the holder's name
port = { role = "server", slot = "beacon.port" }      # one of its host-scope slots

[roles.server]                         # the part of a role: added for its holders
description = "Runs the beacon."
use = ["beacon"]

[roles.server.from.beacon]
viewers = { role = "viewer" }          # a `many` role reads as a list

[roles.viewer]
many = true                            # any number of hosts, none included

# hosts/laptop/host.toml
[take]
watch = "server"                       # or a list: ["server", "viewer"]
```

- **The part is a node below its set**, `<set>/<role>`, which the set leads to only
  for a host that takes that role. A part has `description`, `many`, `use`, values and
  `from`; it only adds (no `off`), and it is reached with `take`, never with `use`.
- **Holding** a role: the host takes it *and* its own tree reaches the part. Cuts work
  by path as everywhere: cutting the set or the part drops the role (and the `take`
  warns); cutting a member of the part (`off = ["beacon"]`) keeps the role, and
  readers still read its slots.
- **Values.** Part values and values read from roles are set layers (level 1). A part
  is nearer than its set (its values beat the common part); a set that contains the
  set contains its parts too. The own file still decides, as a deviation. A read is
  `{ role; slot? }`: without `slot`, the holder's name; with it, the holder's
  resolved value of that host-scope slot (its own file decides it). A single role
  gives one value, a `many` role the list of its holders' (sorted by host name).
- **Soundness.** A read comes from the other host's spec, resolved on its own (its
  `diagnose`, without its users), never from its NixOS configuration: building one
  host evaluates no other system. A slot that a `from` writes cannot be read by
  another `from` (`role_chain`), so a read never waits on a read.
- **Users** do not take roles (`take` in a user file is an unknown table). What a user
  reaches below a set includes the parts the host holds; a host-scope read is resolved
  for the host, a user-scope slot can read a role too, per user.
- **Errors.** `role_missing`: a single role that a slot reads, where its primitive is
  on, held by no host (in the set file). `role_ambiguous`: a single role held by
  several hosts, reported to every reader and every holder. `role_chain`: above.
  Shapes, unknown roles or sets, a read of a slot that is not host-scope, a value and
  a `from` for the same slot of one part, and a read of the wrong type use `shape`,
  `unknown`, `scope` and `type`; a part that uses its own set is a `cycle`.
- **In Nix** (§2.6). `take`, `roles` and `from` may be written in the Nix spec too
  (`hosts.<H>.take`, `sets.<S>.roles.<r>`, `sets.<S>.from.<p>.<s>`). They join the
  TOML side key by key (a set in `take`, a role, a slot in `from`); the same key with
  different values on both sides is `source_conflict`. A host that exists only in the
  Nix spec holds roles like any other, and its holders are seen by every host.
- **Legacy nodes** (§2.2) may be in a part like any node; `legacyOf` is checked for
  each holder (a holder outside it gets `legacy_host` in its host file).
