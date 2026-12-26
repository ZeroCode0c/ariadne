# Design of the configuration graph

**English** · [Español](DESIGN.es.md)

This document explains **why** the configuration graph is the way it is. The
[SPEC](SPEC.md) (§1 and §2) says what each command and each file does; this is the
philosophy every change must follow. If you are going to touch the compiler, add a
primitive, create a set or draw the atlas, read all of it first. If something you
want to do contradicts this document, either the change is badly framed or this
document needs revising first; do not solve it with a quiet exception.

The end (§10) says which parts are implemented and which are not; §11 to §14 are
the later additions (spec sources, legacy nodes, roles between machines, operations).

---

## 1. The problem

A NixOS configuration for several machines grows by accretion. Each new tool is
spread over several files (the package here, its alias in the shell configuration,
its group in the user's), the differences between machines are written as
`if host == "…"` inside modules that should be general, and the only way to know
what a machine has and why is to remember it.

What we want is to be able to **see** the configuration as a graph, at whatever
depth is needed (machines, ecosystems, tools, the immediate configuration of a
tool), and to **edit** it from there: connect an ecosystem to a machine, switch
off one specific piece on a single machine, copy a whole configuration to another
machine, or group machines. And we want a compiler that prevents breaking the
abstractions, so that nothing depends on the memory of whoever writes the code.

Two ideas hold up everything else:

1. **Visual order comes from structural order.** If the pieces of the system are
   classified well, the view comes out ordered by itself. Disorder is not fixed by
   drawing it nicely.
2. **An ecosystem is not a piece.** Docker is not one thing: it is a service, a
   terminal interface, some aliases and a permission. Treating an ecosystem as a
   primitive is the main source of disorder.

## 2. Two axes: what a piece is and what it is for

Every piece of configuration has a **kind**, rigid and unique, that says what it
*is*. It can also **belong** to any number of sets, which say what it is *for*.
These are independent axes and they never mix.

### 2.1 Kinds of primitive

| Kind | What it is | Examples |
|---|---|---|
| **Fact** | Something true of the machine, not a preference | disks, GPU, Wi-Fi interface, `stateVersion` |
| **Policy** | System-wide behaviour with no tool of its own | locale, zram, Nix GC, firewall |
| **Package** | A binary that is available, and nothing more | `jq`, `ripgrep` |
| **Program** | A tool with its configuration | git, yazi, tmux, lazydocker |
| **Service** | A process that runs by itself, with state and maybe ports or secrets | the docker engine, mpd, jellyfin |
| **Setting** | A typed value that is not yes/no | graphics profile, keyboard layout, kernel |

Two more kinds are never primitives of their own: they are **owned nodes**, declared
by the primitive they come from (§2.2):

| Kind | What it is | Examples |
|---|---|---|
| **Fragment** | What one primitive contributes *inside another* | lazydocker's aliases in zsh, a language in Neovim |
| **Effect** | A script that changes state outside the store on activation | create `~/projects`, seed a theme cache |

And one kind is the exception that admits the rules are not met yet: **`legacy`**,
an existing per-machine module brought into the graph as one node (§12).

**Rule:** a primitive has **exactly one kind**. If describing something takes two
kinds ("it is a service and it also ships a TUI"), it is two primitives and,
probably, a set that groups them.

What looks like a kind and is not one is an **attribute** of a primitive: its
origin (nixpkgs, overlay, its own input), how it is configured (Nix, dotfiles,
mixed), its scope (system, user) or its role in a relationship between machines
(server, client).

### 2.2 Fragments and effects hang from their origin

A fragment is not switched on or off by itself: **its origin drags it along**.
lazydocker's aliases exist because lazydocker is there; if lazydocker is switched
off, its aliases disappear with it, without anyone having to remember to remove
them from the zsh configuration. That is why a fragment is declared **next to its
origin** and not in the target file. The target (zsh) does not know who its pieces
come from.

The same holds for effects: they belong to their owner.

In the graph, a fragment is a child node of its origin, with an edge to its
target. It can be switched off separately (lazydocker yes, its aliases no), but it
can never be switched on without its origin. So `use` may not name it: a fragment in
`use` would be a path to it that does not pass through its origin, on even where its
origin is cut. To keep only some of an origin's fragments, use the origin and cut
the others with `off`; the compiler says so (`owned_in_use`).

### 2.3 Sets

A **set** is a named node that contains primitives and other sets. It has no kind,
because it is heterogeneous by nature. It has two uses, which are the same
mechanism:

- **Ecosystem:** what serves one purpose (docker, python, music).
- **Machine role:** what is given to several machines ("dev", "full desktop").
  This is how machines are grouped: a role is a set put on all of them.

A set is independent of machines and users: whoever wants it puts it on. The case
that motivated this is a set like `bob`, holding what one person needs, where that
person is neither a machine nor a user account of the system: the machine where
they work puts it on.

## 3. The general and the specific

Every primitive is split into two sides that never touch:

- **The general side** lives in the primitive's directory: its interface (the
  *slots*, fields the primitive does not decide) and its implementation, written
  only in terms of those slots.
- **The specific side** lives outside, as data: which machine or which user uses
  it, and with which values.

**A general module never knows who it is built for.** It does not receive the
machine's name or the user's, and it cannot ask for them. Whatever depends on who
uses it is a slot, and the specific side sets the value. This is not a style
recommendation: the compiler removes those arguments and rejects a module that asks
for them (§8).

### 3.1 Who decides what: scopes

Each slot declares who decides it; the table says the file of its own where each is
written:

| Scope | Decided by | Where it is written | Example |
|---|---|---|---|
| `host` | the machine | `hosts/<H>/host.toml` | that the docker engine runs |
| `user` | the user, on any machine | `users/<U>/user.toml` | their git identity |
| `user@host` | the user, on one specific machine | `users/<U>/on/<H>.toml` | their music folder on desktop |

That is the nearest place, not the only one. A set can give a value of any scope
(machines and users alike put sets on), and a user's file for one machine,
`on/<H>.toml`, can also give their `user` slots, for that machine only (it is
nearer than their general file, §5).

**The user is an abstraction of its own, not a detail of the machine.** What is
theirs travels with them to any machine that hosts them. The machine says whom it
hosts and nothing else about them.

## 4. The graph

```
machine ──uses──▶ set ──contains──▶ set ──contains──▶ primitive ──▶ fragment
   │                                                     │
   └──uses──▶ primitive                           slots with values
user ──uses──▶ …   (the same, with their own edges)
```

- The **nodes** are sets, primitives and fragments. Each has a name unique in the
  whole graph: a set and a primitive cannot share a name. That is why the
  ecosystem is called `docker` and its service `docker-engine`.
- **Use edges** go from whoever puts something on (a machine, a user, a set) to
  what it puts on.
- **A node is one, shared.** Two machines that use `docker` are connected to the
  same node, not to two copies. Copying a configuration to another machine means
  connecting that machine to the same set, never duplicating values.

### 4.1 On means reachable

**A primitive is on for whoever uses it if and only if it is reachable from their
use edges.** There is no separate switch to keep in sync with the graph: being
connected *is* being on.

For a machine, what is reachable is computed from what its `host.toml` puts on. For
a user on that machine, from what the machine puts on plus what the user puts on. A
set that arrives by two paths (a diamond) counts once.

### 4.2 Switching off is cutting a node, at any depth

Whoever uses a set can switch off **any node of its tree, however deep**, without
touching the set:

```toml
# hosts/laptop/host.toml
use = ["dev"]              # dev contains docker, which contains lazydocker
off = ["lazydocker"]       # on laptop, no lazydocker; the rest of dev, yes
```

The rule is one of reachability: **the cut node is removed, and everything that was
reachable only through it is off.** Whatever also arrives by another path that
passes no cut stays on. Cutting `docker` switches off the engine, lazydocker and
its aliases; cutting `lazydocker` switches off lazydocker and its aliases and keeps
the engine; cutting the fragment `lazydocker/aliases` leaves lazydocker without
aliases.

Since each node appears only once in the tree of whoever uses it, **the name is
enough to point at it**: no paths are needed. If `lazydocker` arrives through `dev`
and through `ops`, cutting it switches it off on that machine, wherever it comes
from. That is what "on this machine I don't want lazydocker" is expected to mean.

A cut lives **in the file of whoever uses the set**, never in the set. The set stays
the same for everyone else. In the drawing, the machine stays connected to the
ecosystem; what changes is its edge, which carries a mark of which parts it
switched off.

A set can also cut inside what it includes (`dev` includes `docker` but without
`lazydocker`). That changes the set for everyone who uses it, and it is the way to
say "this role never carries that piece".

Disconnecting and switching off are different operations:

- **Disconnecting** removes the edge (`use`): the machine no longer has the whole
  ecosystem, and nothing of it appears in its view.
- **Switching off** cuts a node (`off`): the machine stays in the ecosystem and you
  can see which part it rejected.

### 4.3 Cutting without breaking

Switching a node off never breaks the build silently. If another node that stays
on needs it (a fragment without its origin, a primitive that requires another),
that is an error saying who needs it and what the options are: cut the one that
needs it too, or do not cut.

Scope also limits cuts. A user can switch off what the machine gives them that has
a user half (their TUI, their aliases), but not a machine service: that is the
machine's decision.

The exact rule works by **halves**: the machine switches system halves on and off;
each user, user halves. A primitive with both (for example `packages`) can be
brought or cut by a user, and that only affects their user half; the system half is
still decided by the machine. Something with no user half (a service) cannot be
touched by the user.

The other way round, the machine does rule over what its users bring: an `off` in
the machine's file also cuts what its users bring ("on this machine there is no
ncmpcpp, whoever brings it").

### 4.4 What a set asks for outside the scope of whoever puts it on

A user can put on a set that contains a machine service (something with no user
half). The user does not decide the machine, so that switches nothing on: it is a
**requirement**. If the machine lacks that service, the build fails saying "your
set needs docker-engine and this machine does not have it; put it on the machine or
put the set on the machine". A system service is never switched on because a user
asked for it.

The same holds for values: a user's own set may give host-scope slots, but the
machine decides them, so those values must match what the machine already has (for
a list, every item must be there). Otherwise it is an error, not a silent override
in either direction.

## 5. Values: the nearest decides

Slots take their value in layers. **The rule is that whoever is nearest to the user
of the slot decides:**

1. The primitive's default is the farthest.
2. A set decides over what it includes: if `dev` sets a value that `docker` also
   sets, `dev` wins.
3. The own file of whoever uses it decides over all its sets.
4. For a user, their file for one specific machine decides over their general file.

If two sets that do not contain each other give different values to the same slot,
that is a **conflict**. Neither wins by list order: it is an error, and anything
nearer to both settles it (a set that includes both, or the own file).

Lists declared as a sum (`merge = "union"`) have no conflicts: each layer adds its
items. That way several sets can hang packages on the same list without stepping
on each other.

Maps declared key by key (`merge = "keys"`, for attribute sets) apply the same rule
to each key: every layer adds its keys, and for each key the nearest layer that gives
it decides. The general stays and the specific adds to it: a default that themes the
panel, a set that themes the editor and a user who changes only the terminal give a
map with all three, and on one machine the user can change the terminal again
without restating the rest. Two sets that do not contain each other and give the
same key different values are a conflict on that key, settled as any other; a file
overriding a set's key is a deviation of that key. No layer removes a key a farther
one gives, as no layer removes an item from a `union` list: what is general cannot
be erased from below by accident. A primitive whose keys must be switchable off says
so in its value type (a value it reads as "none"), and one whose map is decided whole
by the nearest layer keeps `merge = "single"`.

An own file changing a value from a set is neither an error nor a warning: it is a
legitimate decision of that machine, and it is recorded as a **deviation** (§6) so
that it can be seen.

## 6. The uniform is invisible, the different is visible

The graph has to stay readable with many machines. That is why difference is the
only thing drawn:

- If every machine that uses `docker` uses it the same way, the atlas shows only
  the edges: there is nothing to look at.
- If a machine cuts a node or changes a value, its edge carries the mark, and the
  affected node appears off or different **only in that machine's view**.

The compiler computes those **deviations** (per set: who uses it and, per node, who
cuts it or changes its values), and **suggestions** come out of them:

- If **every** machine that uses a set cuts the same node, that node does not
  belong in the set: the suggestion is to remove it from the set.
- If every machine that uses a set gives a slot the same value, that value belongs
  to the set: the suggestion is to move it there.
- If nobody uses a set, it says so.

These are suggestions, not errors: the user decides whether to refactor. But the
system tends to tidy itself, because every redundancy becomes visible.

## 7. Collapse levels

You see at whatever depth you need, and every level can be folded:

```
machines → sets → included sets → primitives → fragments and slots → NixOS options / dotfiles
```

Sometimes you want to see a whole ecosystem, sometimes one tool of the ecosystem,
sometimes the immediate configuration of that tool. It is the same graph at
different depths. The atlas only draws: it reads the graph the compiler publishes
(`ariadne graph --json`) and edits through `ariadne spec`, which compiles again and
undoes the change if it breaks something. It never writes files on its own and
never decides values.

Several writers share those files: a person in an editor, the atlas, nixctl
committing and pulling between machines. Ariadne never commits or pushes; what it
gives them is a guarantee about its own writes. It edits under one lock per
repository (the one nixctl takes while it commits), writes a file only if it is
still what the edit was planned from, and when it undoes an edit it leaves alone a
file someone else wrote in the meantime rather than throw their work away. A caller
can say what it read (`--expect`, a hash per file) and is refused if that is no
longer so; it can ask that an edit be checked against a commit instead of an
uncommitted working tree (`--base`), so that a half-finished change elsewhere
neither blocks nor hides a problem; and it can repeat an edit without it failing
when it is already done (`--idempotent`), which a sync tool needs when it replays
edits.

Atlas operations and what they do to the files:

| In the atlas | In the files |
|---|---|
| Connect a machine to an ecosystem | adds the set to `use` in `host.toml` |
| Disconnect it | removes it from `use` |
| Switch a node off on a machine | adds the node to `off` in `host.toml` |
| Switch a node off for a user | adds the node to `off` in `user.toml` or `on/<H>.toml` |
| Remove a node from the ecosystem for everyone | removes it from the set (or cuts it inside the set) |
| Change a value on a machine | writes the slot in `host.toml` (recorded as a deviation) |
| Change one entry of a map slot (one application's colours, say) | `set P.S.KEY`: writes that key only; the map is still one value, which the nearest file decides whole |
| Group machines | creates a role set and connects it to each one |
| Create a collection (an ecosystem, a role set, an empty one to fill) | `new-set`: creates `sets/<S>.toml`, with its description if given |
| Describe it | `describe`: writes `description` in the set |
| Put a collection inside another, or a primitive in it | `attach` on the set: adds it to the set's `use` |
| Delete a collection | `rm-set`: deletes the file, only once nothing uses, cuts or takes it |
| Give a machine a role of a set | `take`: adds the role to `[take]` in `host.toml` |
| Release it | `untake`: removes it from `[take]` |

Every row is one op, and none is a bundle of others: the atlas can offer any edge on
its own. Creating, wiring and deleting several at once is a batch of them (§14). Two
of them refuse instead of guessing:

- **Deleting a set that is still used is refused**, with the list of files that use,
  cut or take it, rather than cleaning them up. Each of those is a decision of
  another file's owner (a machine that cuts a piece of the set, a user who brings
  it); dropping them silently would be the change nobody saw (§15). The front end
  can offer the edits that free the set, and one batch can make them and delete it.
- **Taking a role the machine cannot hold is refused.** A machine holds a role only
  if it takes it and its tree reaches the role's part (§13); a take it does not reach
  is only a warning for the compiler, so `spec` says it before writing: attach the
  set first (in the same batch, if wanted).

Names follow the compiler's rule and nothing stricter: a set may not be called like a
primitive (nodes share one namespace, §4), but may share a name with a machine or a
user, which are not nodes.

## 8. The compiler: so that memory is not needed

Every rule in this document is checked by the compiler; none depends on someone
remembering it. The checks come in three layers, from strongest to weakest:

1. **By construction.** What a module does not receive, it cannot use: the halves
   of a primitive receive only the module system's own arguments (`config`,
   `options`, `lib`, `pkgs`, `modulesPath`, `utils`) and the `inputs` the instance
   chooses to give them; never the machine, the user, `osConfig` or any other
   `specialArg`. The machine's name exists as data (`<ns>.host.name`, to display it
   or name something), and the analysis prevents code from comparing it with a
   concrete name. Slot values are read-only options with a single writer, the
   compiler; any other module that writes them does not compile, not even with
   `mkForce`.
2. **By types.** Each spec file is validated against the declared slots: unknown
   primitive or node, wrong type, wrong scope (saying which file it goes in),
   conflict, cycle, unmet requirement, a cut that breaks a dependency. **All errors
   are reported together**, each with its file and the way to fix it.
3. **By analysis.** What Nix cannot prevent is searched for in the code: no file of
   a primitive names a machine or a user in its code (comments do not count), nor
   holds absolute paths under `/home/` (a repository path such as `modules/home/…`
   is not one).

And a **conformance** check, which the flake turns on by listing its module
directories (`conformance.modules`; the intent is the whole repository, not only
what has already been migrated): every module there is part of a primitive (or of
a legacy node, §12) or appears in an explicit list of pending modules with its
intended kind. Modules that still branch
per machine are known, recorded debt; the debt is shown and **can only go down**. A
new module that is not classified, or that branches per machine, is an error.

One vocabulary: files and declarations always use the same English names (`use`,
`off`, `slots`, `scope`…). Translating configuration files only duplicates what the
compiler has to understand. Only messages are translated.

## 9. How to decide where something goes

Faced with a new piece, in this order:

1. **Is it true of the machine, not a preference?** It is a fact, in that machine's
   `host.toml`.
2. **Is it a binary with no configuration?** A package: an entry in a package list
   (the machine's, the user's or a set's).
3. **Is it a tool that gets configured?** A program. **Does it run by itself, with
   state?** A service. **Is it a value to choose?** A setting. **Is it general
   behaviour with no tool?** A policy. Each is a primitive of its own.
4. **Is it something one tool puts into another** (an alias in zsh, a language in
   Neovim, a user group)? A fragment, declared next to its origin.
5. **Is it a script that touches state outside the store?** An effect, of its
   owner.
6. **Are they several pieces that go together for one purpose or role?** A set.
   Never a bigger primitive.
7. **Does it depend on who uses it?** It is a slot of the primitive, with the scope
   of whoever decides it. Never an `if` inside the module.

Mistakes this design exists to prevent:

- A primitive that mixes kinds. An early docker primitive put the service,
  lazydocker and the aliases into one, and that is why the TUI alone could not be
  switched off.
- An `if host == "…"` inside a general module.
- Copying values between machines instead of putting on the same set.
- Declaring a fragment in the target file (the alias in `zsh.nix`) instead of next
  to its origin.
- Putting on the machine what belongs to the user, or the other way round.
- Solving an odd case with an exception in the compiler instead of revising this
  document.

## 10. Status

Implemented (SPEC §2): everything in §2 to §8 and §11 to §14, except what is listed
below. Primitives with slots and scopes; owned nodes (fragments and effects) hanging
from their origin; `use` and `off` on machines, users and sets, with
on-by-reachability and cuts at any depth; dependencies (`needs`); requirements; "the
nearest decides", with deviations instead of warnings; suggestions (a node everyone
cuts, an unused set); halves that do not see the machine or the user; read-only
options; the name check; conformance with recorded debt; the spec written in TOML,
in Nix or in both (§11); legacy nodes (§12); roles between machines (§13); the
published graph (schema 2, with a JSON Schema) and `ariadne graph|check|explain|spec`
(and `nixctl`, which wraps it), with `spec off|on` to cut and undo.

Pending:

1. **The atlas** (§7): a viewer that reads the graph and edits with `ariadne spec`,
   drawing role edges (§13) apart from use edges.
2. The suggestion to move a value everyone repeats into the set (§6).
3. **Migrating** what is left on the pending list and in legacy nodes, starting
   with the highest debt.

## 11. Spec sources: Nix and TOML

The spec files are TOML because TOML is data: the CLI and the atlas can read it,
edit it while keeping comments, and check the edit (SPEC §1.5). But some values
are easier to write in Nix (a value computed from another, a list shared with code
that already exists in the flake), and a flake that already keeps its per-machine
data in Nix should not have to rewrite it to adopt Ariadne.

So the compiler also accepts a `spec` argument: a Nix attrset (or a file returning
one) with **the same tree as the files**, `hosts.<H>`, `users.<U>` (with `on.<H>`)
and `sets.<S>`, and the same frame keys, `take`, `roles` and `from` (§13) included.
There is one vocabulary in both sources, so nothing new has to be learned and every
rule of §4, §5 and §13 applies unchanged. A machine, a user or a set may live in
either source or in both.

A Nix entry and its TOML file are **the same level**, not two layers. If Nix were a
layer above or below TOML, the order would become a hidden rule about which one
"wins", and moving a value from one source to the other would change its meaning.
Instead they are joined: lists of names (`use`, `off`, `users`) and `union` slots
add up, tables join key by key (a set in `take`, a role, a slot in `from`, a `keys`
map), and a value both give differently (a `single` slot, a set's description, the
same key of `take` or of a `keys` map) is an error (`source_conflict`), the same way
two sets that disagree are a conflict (§5). Neither wins by position.

The Nix side is checked like a file of its kind, on its own, so its mistakes are
reported against the attribute and the line where they are written, not against a
TOML file that may not exist. Every value keeps its source (the file, or the Nix
attribute and line), so `explain` can still say where it came from. The graph says
which sources are in use (`sources`), which file and which attribute make up each
machine, user and set (`spec_files`), and what Nix gives each file (`nix_spec`).

The CLI edits only TOML: Nix is code, and rewriting it safely is not possible in
general. An edit that would change, repeat or remove what Nix decides is refused
(`graph_from_nix`), pointing at the attribute to change by hand; what joins (a
`union` item, a name in `use`, a key of a `keys` map Nix does not give) can still be
added in TOML.

## 12. `legacy`: adopting before migrating

A flake that adopts Ariadne usually has a body of modules that branch per machine,
read `specialArgs` and break every rule of §3. Migrating all of it before anything
works is not realistic, and leaving it outside the compiler makes it invisible: the
graph would describe only part of each machine, and the part it hides is the one
that most needs attention.

A **`legacy`** primitive wraps such existing modules: its halves are the
`nixos.nix` / `home.nix` of its directory, or the paths its declaration gives
(`nixos = ./config.nix;` in `hosts/desktop/default.nix`). It is mounted **without**
the visibility rules of §8 and without the name analysis, because that is exactly
what it cannot satisfy yet, but in exchange it is:

- **listed**: it is a node of the graph like any other (on by reachability,
  cuttable, and a cut legacy node mounts nothing), and its catalog entry has
  `kind: legacy` with the files it is made of;
- **counted**: its debt is the lines of code of those files. With conformance (§8),
  each legacy node is recorded under `[legacy]` in the pending file, with its debt,
  which can only go down; its files need no pending entry of their own;
- **bounded**: it declares `legacyOf`, the machines it may be used on. A legacy node
  is per machine on purpose: it is the machine-specific code that has not yet been
  split into general primitives and slots, and it must not spread to other machines
  as if it were general. On anywhere else, whoever brings it, is an error
  (`legacy_host`) in the file whose `use` brought it.

It has no slots and owns no nodes (error `legacy_shape`): it is not an interface,
only a container for what has not been designed yet. It is a kind on its own so that
a reader of the graph always knows which parts follow the rules and which do not.
The goal of each legacy node is to disappear: carving a primitive out of it lowers
its debt.

This also covers configuration local to a single machine, which earlier versions of
this design left out: until it becomes general primitives, it is a legacy node bound
to that machine. A legacy node may be used anywhere a node can, a set or a role's
part (§13) included; `legacyOf` is checked against every machine it reaches.

## 13. Roles between machines

Some configuration is a relationship, not a property of one machine: a syncplay
server and its clients, an NFS server and the machines that mount it, a cache and
the machines that pull from it. The client needs the server's address; the server
may need to know its clients. Written by hand, the server's name is copied into
every client, which is the copying of values §4 forbids: moving the server means
editing everyone, and nothing warns when two machines think they are the server or
none is.

A relationship belongs to an ecosystem, so it lives **inside the set**: a set
declares **roles** (`[roles.server]`), each with its **part**, what the machines
that **take** it get on top of the set's common part (`[take] watch = "server"` in
their `host.toml`). A slot **reads** its value from whoever holds a role of the same
set (`[from.viewer] port = { role = "server", slot = "beacon.port" }`): that
machine's name, or one of its host-scope slots. Moving the server is one line. The
exact form and the errors are in SPEC §2.7.

Why this way, and not another:

- **The set declares the read, not the primitive.** The primitive stays general
  (§3): it knows nothing of sets or role names, and two sets can wire it
  differently. What is read is one more set layer, so "the nearest decides" (§5)
  and deviations (§6) apply unchanged; the machine can still decide another value.
- **The part is a node below its set** (`watch/server`). Cuts work by path, as
  always (§4.2): cutting the set or the part drops the role; cutting a member of the
  part cuts just that member and keeps the role. A part only adds; it does not cut.
- **What is read is the other machine's spec, not its configuration.** Each machine
  builds on its own: the value comes from resolving the other machine's host file
  with its sets, without evaluating its NixOS. A slot that a read writes cannot be
  read in turn by another (`role_chain`), so there are no chains and no recursion.
- **Roles belong to machines.** A user takes no roles; what they reach below a set
  includes the parts their machine holds. A machine written only in Nix (§11) holds
  roles like any other, and every machine sees it.
- **Halves do not see roles.** There is no option listing who holds each role:
  whatever a half needs reaches it through a slot, like everything else (§8), so no
  module can branch on a role.
- A role is held by one machine unless it says `many = true`; then it reads as a
  list (the clients a server lets in), which may be empty, sorted by machine name.

The errors are the ones memory used to hide: a single role someone reads and no
machine holds (`role_missing`), a single role held by two machines
(`role_ambiguous`, reported to every reader and every holder) and a read of what
another read writes (`role_chain`). The graph lists who holds each role, per set and
per machine, and every value read from a role records the role and the machines it
came from, so `explain` shows it and the atlas can draw these edges between machines
as a kind of their own, distinct from use edges.

## 14. Operations: edits that travel

A person edits the spec on more than one machine, and the files meet again through
Git (nixctl carries them). A line-based merge knows nothing of what was meant: two
`attach` lines added to the same `use` list are a textual conflict, while an
`add x` here and a `remove x` there merge cleanly into a result nobody asked for. So
every `spec` edit also exists as an **op**, the edit itself rather than its diff, in
a form Ariadne owns and versions (SPEC §1.6), and a commit carries its ops as
trailers.

- **The op is what `spec` was told, made canonical**, not a description of the
  resulting file: one spelling per value (the literal the editor writes), the
  shape `spec batch` reads, so an op can be fed back unchanged. `v` makes the format
  replaceable without guessing.
- **Replaying is pure.** Applying an op touches only its file, through the same
  editor `spec` uses, without evaluating Nix: fast, deterministic, testable with
  property tests. What needs the graph (names, scopes, the Nix spec, does the flake
  still build) is checked when the files are finally written, by `spec` itself.
- **Manual is a fact, not a guess.** A commit is "manual" when replaying its ops on
  its parent does not give its spec files byte for byte. Then the tool moving it
  knows it must carry the diff, not the ops; when it is not manual, the ops are the
  whole story and can be replayed elsewhere.
- **Commutation is about files.** Two ops are independent when they touch different
  keys or different items of one list; the same when they mean the same; a clash
  when their order decides. Layers (a user's file against the same user's file for
  one machine) are not a clash: both edits stay, and the nearest decides, as
  always (§5). Where it is not obvious (a whole value against one of its items), the
  table says clash: a false alarm costs a question, a silent wrong merge costs a
  broken machine.
- **Same data, not always the same bytes.** Edits are written where the editor puts
  new lines (§1.5 of SPEC), so two independent insertions in one file land in the
  order they ran. That is promised as equal data, not equal text, because the order
  in which two people added things to a list carries no meaning to keep.
- **A set's existence is a key too.** Creating and deleting a set (`new-set`,
  `rm-set`) are ops on the file itself: they clash with any other edit of that file,
  and deleting clashes with any edit elsewhere that names the set, since one of the
  two is refused in one of the orders. Creating a set and attaching it somewhere are
  independent for the files, but the attach **needs** the set; replaying holds back
  an op whose set a held-back creation would have made, instead of letting it fail
  as a missing node. Taking and releasing a role are items of a list, like attaching.
- **The vocabulary grows without a new version.** The set and role ops joined the
  first eight ops under `v: 1`, because nothing that existed changed meaning: an
  older reader does not know them and calls such a commit manual, which only means
  it carries the diff instead of the ops. A version is spent on a change of meaning,
  never on a new word.
- **Rebase the ops, not the text.** When a machine's edits meet what arrived,
  `spec replay --onto REV` applies its ops one by one to REV's files instead of
  merging lines. An op whose effect is already there is done; one that clashes with
  an op that arrived is held back for a person (and so is a later one that depends on
  it), and the rest go through: one question does not stop the others. Whether the
  result still builds is asked once, at the end, of the compiler, on a clean
  checkout of REV, and the main checkout is written only where it is still REV's.

## 15. What a change does

Applying someone else's changes (a pull from another machine, a branch) is where
memory used to fail: a line in a set looks harmless and removes a program from three
machines, or moves a server. The graph already says what each machine is made of;
comparing two graphs says what a change does to them, before it is applied.

- **Compare graphs, not files.** A diff of spec files shows lines; the graph shows
  consequences (a node no longer reached, a value decided by another layer, a role
  that moved, an error that appears). So `ariadne diff` takes two graph documents and
  is a pure function of them (SPEC §1.7): testable without Nix, and usable by any tool
  that holds both.
- **Per destination, then grouped.** Each machine and each user on it is a
  destination, because that is what gets built. The text summarises by what changes
  ("removes ghostty on desktop and laptop") before the details, since the first
  question is who is affected.
- **Why, on each side.** A node turned off comes with the path that used to reach it
  and the file that cuts it now; a value with the layer that decided it before and
  after (§5), so the answer to "why did this change" is in the output, not in a
  second `explain`.
- **Symmetric by construction.** Swapping the two graphs swaps every pair and nothing
  else, which the tests check on random edits; an asymmetry would mean the diff is
  telling one side of the story.
- **Revisions, not files by hand.** `diff REV1 [REV2]` evaluates each revision in a
  temporary worktree (the machinery `spec --base` already had) and keeps its graph in a
  cache keyed by commit and `flake.lock`: a commit's graph never changes, so asking
  twice costs one evaluation. The working tree is never cached; it is what is being
  edited.

## 16. How far an edit reaches

A line in a shared set is one edit for whoever writes it and a change on every machine
that uses the set. The person on one machine usually means "here"; the file says
"everywhere". `spec` says which destinations an edit changes before it is written, and
offers the edit that would change only one of them.

- **The compiler decides, not a copy of it.** What an edit changes is computed by
  evaluating the graph with the edit, in a scratch checkout, and comparing the two
  graphs (§15). A second implementation of reachability and of "the nearest decides" in
  Python would drift from the compiler the first time either changed, and a warning
  that is sometimes wrong is worse than none: people learn to ignore it.
- **Guesses may only propose.** Offering an alternative means finding an edit, which
  the graph alone does not give; a small model of reachability proposes cuts and skips
  those it already knows reach too far. Nothing it says reaches the user unchecked:
  each alternative is evaluated too and kept only if it changes its destination exactly
  as the wide edit does there and nothing else. A model that drifts costs a missed
  alternative, never a wrong one.
- **Pay for what is asked.** Every evaluation is a `nix eval`. Only narrowing edits of
  shared files are looked at; the check `--yes` makes anyway is reused as the edit's
  evaluation; alternatives on different machines are checked together (a machine's own
  file reaches only that machine); `--here` checks only the one the caller can use.
- **It warns, it does not forbid.** Changing every machine is sometimes exactly what is
  meant. The warning comes with the diff and `--yes` still writes; the front end (nixctl)
  decides whether to ask.

## 17. One owner per command

nixctl started as the home of everything here and still fronts it: `nixctl graph`,
`nixctl spec`… A list of "the commands that belong to Ariadne" kept in nixctl would go
stale with the first command Ariadne adds, and an argument nixctl re-parsed would
behave differently from the same argument given to `ariadne`. So Ariadne says what it
owns (`ariadne commands`), and nixctl forwards those commands as they are, arguments,
output and exit code untouched. Each command has one owner and one behaviour,
whichever name it is called by.

## 18. Disconnecting is not deleting

What stops being used leaves `use` and its code stays: its directory, its catalog entry, its
declaration. That way it comes back in one line, and configuration that took effort to get
right is not lost. The compiler already allowed this silently, and that was the problem: from
outside, **a decision and an oversight look the same**. A node nobody uses may be something
switched off on purpose last month or something left dangling a year ago, and there was no
way to ask.

So a disconnection is **declared**, under `[disconnected]` in the same file as `[pending]`
and `[legacy]`. `since` is the date the decision was recorded: something never in use has no
date it stopped, and what the clock needs is a date that can be checked.

```toml
[disconnected]
mullvad = { since = "2026-12-26", why = "replaced by mullvad-browser" }
```

And so there is a verb that lists them, `ariadne disconnected`: what is kept to be reused has
to be findable, or the reason for not deleting it is lost anyway. `check` suggests
`unused_node` only for the ones nobody declared, so the warning does not fight the principle:
it reports oversights, not decisions. It also checks the two ways these notes rot: one naming
a node that **is** in use (`stale_disconnected`), and one naming something the catalog does
not have (`unknown_disconnected`).

The same reasoning applies to `[pending]` (§8): an entry carries `since`, and `check` prints
its age. A count alone reads as a score — "1 pending, debt 0" reads as finished — and one
entry sat like that for 157 days. Its debt was 0 and that was true: debt counts how often the
file names a machine or a user, and its problem was not that, it was being outside the graph.
A metric that does not apply does not yield zero, but it looks like it. The clock has no
opinion: it says how long.
