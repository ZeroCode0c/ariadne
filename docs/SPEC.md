# Ariadne — specification

This file is the **contract** of Ariadne: the graph document the compiler publishes,
the CLI that reads and edits it, and the compiler itself. Tools built on top (nixctl,
the Atlas viewer) depend on what is fixed here. To change the contract, write the
change here first; never change it silently. The internal file map and who owns what
for work in progress: [CONTRACT.md](CONTRACT.md).

**Compatibility with nixctl**, where this started: `nixctl.lib.compiler` re-exports
`lib.compiler` with `namespace` defaulting to `"nixctl"` (and a deprecation warning),
the CLI also reads a flake's `nixctl.graph`, and `nixctl graph|check|explain|spec` call
this CLI with the same JSON.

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
`flake_not_found`). Ariadne reads no configuration file of its own or of anyone
else's: a tool that wraps it (nixctl) passes `--flake`.

**Errors.** With `--json`, an expected failure is the document
`{"schema":1,"error":{"code","message"}}` on stdout; without it, one line
`ariadne: <message>` on stderr. Either way the exit code is 2. `code` is always
English; messages follow `--lang CODE`, else `$ARIADNE_LANG`, else the system's
`LC_ALL`/`LC_MESSAGES`/`LANG`, else English.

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
kept, the one from before if it was undone. A failed evaluation leaves it as it
was, and a cache that cannot be written does not fail the command. A viewer
(Atlas-Config) watches that file to see edits made from anywhere.

### 1.2 Graph document (schema 1)

```json
{
  "schema": 1,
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
                      "from": {"viewer": {"port": {"role": "server", "slot": "beacon.port"}}},
                      "roles": {"server": {"many": false, "description": "…", "use": ["beacon"],
                                           "values": {}, "from": {}}}}},
  "roles": {"studio": {"server": ["desktop"]}},
  "hosts": {"desktop": {
    "ok": true, "file": "hosts/desktop/host.toml",
    "errors": [{"code": "scope", "file": "hosts/desktop/host.toml", "message": "error[scope]: …"}],
    "warnings": [{"file": "…", "message": "…"}],
    "users": ["alice"], "use": ["studio"], "off": ["tui/aliases"],
    "active": ["engine", "tui"],
    "tree": [{"name": "studio", "kind": "set", "via": ["studio"], "file": "hosts/desktop/host.toml", "on": false}],
    "cuts": [{"node": "tui/aliases", "via": ["studio", "base", "tui", "tui/aliases"], "file": "hosts/desktop/host.toml", "by": "hosts/desktop/host.toml"}],
    "deviations": [{"ref": "engine.x", "value": 2, "set": "studio", "set_value": 1, "file": "hosts/desktop/host.toml"}],
    "sets": [{"name": "studio", "via": ["studio"], "attached_in": "hosts/desktop/host.toml"}],
    "values": {"engine": {}},
    "roles": [{"set": "studio", "role": "server"}],
    "user_values": {"alice": {"files": {"user": "…", "user@host": "…"}, "use": [], "off": [],
                              "off_by_file": {"user": [], "user@host": []},
                              "use_by_file": {"user": [], "user@host": []}, "own_sets": [],
                              "active": ["engine", "tui"], "tree": [Node], "cuts": [Cut], "deviations": [Deviation],
                              "sets": [SetUse], "values": {"engine": {"access": Slot}}}}
  }},
  "suggestions": [{"code": "unused_set", "set": "old", "message": "…"}],
  "conformance": {"files": 80, "in_primitives": 10, "pending": 70, "debt": 27, "by_kind": {"program": 28}}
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
  `deviations`: values the own file decides against its sets. A role's part (§2.6)
  appears in `tree` as node `<set>/<role>` with `kind: "role"`, never in `sets`. `used_by`: who
  uses a set (a host, or a user whose `own_sets` has it) and what each of them cuts below it.
- `kind` ∈ `fact | policy | package | program | service | setting` (owned:
  `fragment | effect`). `scope` ∈ `host | user | user@host`. `merge` ∈ `single`
  (the nearest decides) | `union` (lists: every layer adds its items).
- `Slot` = `{"value", "defined": bool, "layers": [Layer…]}`. `Layer` =
  `{"level", "value", "wins": bool, "source"}`; levels are 0 default < 1 set
  < 2 own file < 3 the user's file for this machine. `source` is
  `{"kind": "default"}`, `{"kind": "file", "path"}`, `{"kind": "set", "path",
  "set", "via", "attached_in"}` (with `"role"` when the value is in a role's part) or,
  for a value read from a role (§2.6), `{"kind": "role", "path", "set", "role",
  "hosts", "slot", "via", "attached_in"}`: `hosts` are the holders it was read from
  (one, or every holder of a `many` role), `slot` the `<primitive>.<slot>` read, or
  null for their names; `path` is the set file that says to read it.
- `roles` (top level): who holds each role of each set, over every host with a host
  file (not only the ones the graph was asked for). Per host, `roles`: the roles it
  holds. Per set, `roles`: its declared roles (`many`, `description`, `use`, `values`,
  `from`), and `from`: what its common part reads, `{primitive: {slot: {role, slot}}}`.
- `suggestions[].code` ∈ `drop_member` (everyone who uses the set cuts that
  node in their own file — a cut made by the set itself or by a set inside it does
  not count, and a node the set already cuts is never suggested) | `unused_set`. `conformance` is null unless the flake asks for it (§2.3).
- `errors[].code` ∈ `scope | unknown | shape | type | missing | catalog |
  visibility | hosting | requirement | conflict | cycle | dependency |
  conformance | role_missing | role_ambiguous | role_chain`; `message` is the compiler's own text, in the language the flake
  chose (§2.4). A host with errors does not build.

### 1.3 Views

| Command | Text | `--json` |
|---|---|---|
| `graph` | one line per machine (ok or N errors, users, sets, active primitives) and where each set is used; exit 1 if a machine has errors | the whole document |
| `graph HOST` | users, sets (with `via`), each active primitive with its values and their winning source (or, for `union`, how many layers add to it), off primitives, errors and warnings | `{"schema":1,"host",…the host object}` |
| `graph HOST PRIMITIVE` | every slot with scope, type, merge, description and values | `{"schema":1,"host","primitive":catalog entry,"active","values","user_values"}` |
| `graph --sets` | each set: description, includes, values, where it is used | `{"schema":1,"sets","used_by":{set:[{"host","user","via","attached_in"}]}}` |
| `check` | per machine: ok / errors / warnings; exit 1 if any error | `{"schema":1,"ok","hosts":{H:{"ok","errors","warnings"}}}` |
| `explain HOST P.S [--user U]` | the value and every layer, the winner marked ✓ | `{"schema":1,"host","user","primitive","slot","scope","merge","type","active","value","defined","layers"}` |

A user-scope slot needs `--user` unless the machine hosts exactly one user.

### 1.4 Guarded edits (`spec`)

`ariadne spec OP TARGET … [--yes] [--json]`. TARGET is `host:NAME`,
`user:NAME`, `user:NAME@HOST` or `set:NAME`; its file comes from `files`.

| OP | Arguments | Change in the target file |
|---|---|---|
| `set` | `P.S VALUE` | `[P] S = VALUE`; VALUE is a TOML literal (`true`, `3`, `"x"`, `["a"]`), anything else a string |
| `unset` | `P.S` | removes `S` (and `[P]` if nothing is left in it) |
| `add` / `remove` | `P.S ITEM` | adds / removes ITEM in the file's own list; only for list slots. `remove` of an item that comes from elsewhere is refused (`graph_noop`), pointing at `explain` |
| `attach` / `detach` | `NODE` | adds / removes NODE (a set or a primitive) in the top-level `use` list |
| `off` / `on` | `NODE` | adds / removes NODE (any node, at any depth) in the top-level `off` list; a user may not cut a host-level node (`graph_wrong_scope`) |

Before writing: the target must exist (`graph_unknown_host`, a user must be
hosted somewhere, `graph_unknown_user`), the slot must exist and its scope be in
`accepts` for that kind of file (`graph_wrong_scope`, saying where it goes),
`attach`, `detach`, `off` and `on` need an existing node, and a set may not use itself. An edit that would change
nothing is `graph_noop`.

Without `--yes` nothing is written: the unified diff is printed (`--json`:
`{"schema":1,"op","file","created","diff","written":false,…}`). With `--yes`,
under `Lock("graph")` (`$XDG_STATE_HOME/ariadne/graph.lock`): the file is written atomically (a new file, and its
directories, are created and registered with `git add --intent-to-add`, since a
flake only sees files Git knows), the graph is evaluated again, and if that
fails or any machine has an error it did not have before, the file is put back
byte for byte (a new file is removed and unregistered) and the command exits 1.
Errors that were already there do not block an edit; errors it fixes are
counted. Result fields: `written`, `reverted`, `failure` (`{code,message}` or
null), `new_errors` (`[{host,message}]`), `fixed_errors` (count),
`new_warnings`.

**Batches.** `ariadne spec batch [--yes] [--json]` reads from stdin a JSON array of
edits, `[{"op", "target", "args": [str…]}]` (other keys, such as a `label`, are
ignored). `op` is one of the eight above and `args` are its arguments as strings,
exactly as on the command line (`set`: `["P.S", "VALUE"]` with VALUE a TOML
literal; `unset`: `["P.S"]`; `add`/`remove`: `["P.S", "ITEM"]`; `attach`,
`detach`, `off`, `on`: `["NODE"]`). The edits are planned in order, each on the
files as the edits before it left them (several may touch the same file), with
the same checks as the single op. **Any edit that fails, including one that is a
noop given the earlier ones** (say, the same `add` twice), fails the whole batch:
nothing is written and the command exits 2 with
`{"schema":1,"op":"batch","error":{"code","message","index"}}`, `index` being
the edit's place in the array (0-based; `null` when stdin is not a JSON array,
code `graph_batch_invalid`, which also covers a bad op, target or argument list).
A noop is refused rather than skipped because it means the caller's picture of
the files is out of date.

Without `--yes` nothing is written. Otherwise the whole batch runs under one
`Lock("graph")`: evaluate, plan, write every file (new files and directories
created and registered as above), evaluate **once**, and if that fails or any
machine has an error it did not have before, every file is put back byte for
byte, new files are unregistered and removed with the directories made for them,
and the command exits 1. Output:
`{"schema":1,"op":"batch","count":N,"files":[{"file","created","diff"}],
"written","reverted","failure","new_errors","fixed_errors","new_warnings"}`, one
entry and one unified diff per file in the order the batch first touches them,
covering all of its changes; a file whose edits cancel out is not listed (and not
written). An empty batch, or one whose edits all cancel out, writes nothing and
does not evaluate again (`written: false`, `reverted: false`).

### 1.5 Editing TOML (`ariadne/tomledit.py`)

Spec files are small and hand-written, so edits keep their comments and layout:
a replaced one-line value keeps its trailing comment, a new key goes after the
table's last key, a new top-level key stays above the first table (with a blank
line before it), a new table goes at the end. Only bare keys, top-level and one
`[table]` level. Every edit is checked: the new text is parsed and must equal the
old data with exactly that change (an empty table counts as absent), otherwise
`TomlEditError` and nothing is written (`graph_cannot_edit`). That check is what
protects files the line scanner misreads (dotted keys, inline tables, a
`[table]`-looking line inside a multi-line string).

## 2. Configuration compiler (`nix/compiler`)

Design and philosophy, which every change must follow: `docs/DESIGN.es.md`.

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
};
# NixOS:         modules = [ (c.nixos "desktop") … ];
# Home Manager:  modules = [ (c.home "desktop" "alice") … ];
# For the CLI:   ariadne.graph = c.graph [ "desktop" "laptop" ];
```

Also exported, for tests and tools: `catalog`, `declare`, `load`, `diagnose`
(pure, never throws; its optional `others = { <host> = <host.toml contents>; }` is
every host for roles, §2.6, by default read from `root`), `resolve` (throws every error at once), `validateCatalog`,
`wrap`, `nixosModule`, `homeModule`, `debtOf`.

### 2.2 Declarations and files

One vocabulary: declarations and spec files always use these names.

A primitive is a directory: `default.nix` is `{ lib }: { name; kind;
description; slots; owns?; needs?; }`; `nixos.nix` and `home.nix` are its halves
(both optional); each owned node `<name>` has its halves in `<name>/nixos.nix`
and `<name>/home.nix`.

| Key | Values |
|---|---|
| `kind` | `fact`, `policy`, `package`, `program`, `service`, `setting` |
| `slots.<s>` | `{ scope; type; default?; merge?; description?; }` |
| `scope` | `host`, `user`, `user@host` |
| `merge` | `single` (default) or `union` (lists only) |
| `owns.<o>` | `{ kind = "fragment" \| "effect"; into?; description?; }` — node `<name>/<o>` |
| `needs` | primitives that must be on wherever this one is |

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
  item present).
- **The nearest decides.** Defaults < sets < own file < the user's file for the
  machine. Among sets, a set beats the sets it contains; two sets that do not
  contain each other and disagree are a `conflict`, which any file or set above
  both settles. An own file deciding against its sets is a deviation (in the
  graph), not a warning. `union` lists add every layer's items.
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
  `config`; they are mounted under `mkIf` of their node being on.
- **Single writer.** Values land in read-only options
  `<namespace>.<primitive>.<slot>`; NixOS also gets `<namespace>.host.users`, `<namespace>.host.name`
  (data, never to branch on),
  `<namespace>.on` and `<namespace>.users.<user>.{<primitive>.<slot>, on}`, Home
  Manager `<namespace>.on` and `<namespace>.host.name`. Any other module writing them fails, `mkForce`
  included.
- **Analysis.** On each host, no `.nix` file of a primitive may name that host
  or a user it hosts (as a whole word, in code: `#` comments aside) or contain an
  absolute path under `/home/` (`modules/home/x` is not one).
- **Conformance** (when asked). Every `.nix` file under `conformance.modules` is
  part of a primitive or listed under `[pending]` in `conformance.pending` as
  `"<path>" = { kind, debt }` (`kind`: a primitive or owned kind, `glue` or
  `mixed`). `debt` = how often the file names `host` or `username` in code
  (comments and attribute paths aside). Unlisted files, a higher debt than
  recorded, unknown kinds and stale entries are errors; a lower debt warns to
  record it. The graph's `conformance` sums it up.

### 2.4 Messages

From `ariadne/i18n/<language>/compiler.json`, like the CLI's, so both
languages keep the same keys and placeholders (`tests/test_i18n.py`); every key
the compiler uses and every error code it emits must exist
(`tests/test_compiler.py`). A message reads `error[<code name>]: <text>`; the
code in the graph stays the English one.

### 2.5 Tests

`nix/compiler/tests` (run by `tools/test-compiler.sh` and the flake's
`checks.<system>.compiler`) returns the names of the failing tests. Exhaustive
where it can be: scope (every slot of every test primitive in each kind of
file, against a table written apart from the compiler), precedence over every
subset of layers, and a cut at every node of a nested tree (against an
independent reachability oracle); the suite runs in each language. A fixture
repo (`nix/compiler/tests/repo`) covers files on disk → graph and modules, and
its graph is the CLI's fixture (`tools/make-graph-fixture.sh` →
`tests/fixtures/graph.json`).

### 2.6 Roles between machines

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
