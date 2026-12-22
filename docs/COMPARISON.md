# How Ariadne compares

The same five tasks, done four ways: plain NixOS modules, [den](https://den.denful.dev/),
[Clan](https://clan.lol/) and Ariadne. The aim is to help you choose, not to sell: each
tool is good at different things, and Ariadne is the youngest and least used of them.

What was checked, and how: the den and Clan parts come from their documentation as
published on 2026-12-22 (the pages are listed under [Sources](#sources)); they were not
run. Where the documentation did not answer a question, this page says so instead of
guessing. Corrections are welcome.

## In one table

| Task | Plain NixOS modules | den | Clan | Ariadne |
|---|---|---|---|---|
| Remove X on one machine only | `mkForce false` on its options, or `disabledModules`, in that machine's config | `excludes` on the machine's aspect | not found in the inventory docs: a narrower tag or an explicit machine list | `off = ["X"]` in that machine's file, at any depth |
| A different value on one laptop | a definition in its config; `mkForce` if a shared module sets it too | the value in the machine's aspect; module priorities if another aspect sets it | per-machine `settings` in the instance's role | the slot in that machine's file; recorded as a deviation |
| See where a value comes from | `options.<path>.definitionsWithLocations` (files and values) | diagrams of what reaches each machine; per-value provenance not found | not found in the docs | `ariadne explain HOST P.S`: every layer, the winner marked |
| Client/server across machines | copy the server's name into each client, or read `nixosConfigurations.<server>.config` | not found as a dedicated feature | instance roles; a service reads `roles.server.machines` | set roles; a slot reads the holder's name or a host-scope slot |
| Adopt an existing configuration | nothing to adopt | import the modules into an aspect's class module | import them as machine modules | wrap each machine's modules in a `legacy` node |

The sections below show each task, and then what each tool does that the others do
not, Ariadne included.

## 1. Remove X on one machine only

A shared module enables a program, with an alias that another module adds to the
shell; one machine should not have the program.

**Plain NixOS.** The module's options are switched back in that machine's
configuration, with a priority high enough to beat the shared definition:

```nix
# hosts/laptop/configuration.nix
programs.lazydocker.enable = lib.mkForce false;     # if the module has such an option
environment.shellAliases.lzd = lib.mkForce null;    # and every piece it spread elsewhere
```

or the whole module is removed with `disabledModules = [ ./modules/lazydocker.nix ];`,
which also removes the options it declares (so nothing else may set them). Each piece
that went into another module (the alias) has to be found and undone by hand, and the
shared module usually grows a `lib.mkIf cfg.enable` or a host check to make this
possible. This always works and needs no tool, which is its strength.

**den.** Configuration is grouped into *aspects*; a machine's aspect `includes` others.
An aspect can `exclude` another, which removes it and its nested includes from that
subtree, and an exclude on a host's own aspect also reaches its users
([policies](https://den.denful.dev/explanation/policies),
[aspects reference](https://den.denful.dev/reference/aspects)):

```nix
den.aspects.laptop.excludes = [ den.aspects.lazydocker ];
```

That is the same idea as a cut, at the granularity of aspects.

**Clan.** Machines are assigned to a service instance's roles by name or by tag
(`roles.client.tags = [ "laptop" ];`), and "Clan combines both into one group"
([services intro](https://clan.lol/docs/26.05/guides/services/intro-to-services-revised)).
The 26.05 inventory reference does not document a way to exclude one machine that a tag
selects ([inventory reference](https://clan.lol/docs/26.05/reference/options/clan_inventory));
the documented ways are a narrower tag or listing machines explicitly. Clan's services
are whole multi-machine services, so this task is less central to it than to the
others.

**Ariadne.**

```toml
# hosts/laptop/host.toml
use = ["dev"]          # dev → docker → lazydocker → lazydocker/aliases
off = ["lazydocker"]   # lazydocker and its aliases go; the rest of dev stays
```

The alias is a fragment owned by lazydocker, so it goes with it. The set is not
changed for anyone else. If something still on needs lazydocker (`needs`), the build
fails saying who; `ariadne graph laptop` shows the cut with its path, and every other
machine that uses `dev` is unaffected.

## 2. A different value on one laptop

**Plain NixOS.** Write the value in that machine's configuration. If a shared module
also defines it, two definitions of a single-valued option are an error, so one of them
becomes `lib.mkDefault` or the override becomes `lib.mkForce`. Lists merge, which is
usually what you want but cannot remove an item a shared module added.

**den.** Aspects contribute ordinary class modules (`nixos`, `darwin`, Home Manager…),
so a value set in the laptop's aspect merges with the others under the module system's
usual priorities. A user's configuration can differ per host through host-qualified
aspects (`den.aspects."<user>@<host>"`), and den has a collision policy for class
modules per aspect, per host or global ([aspects reference](https://den.denful.dev/reference/aspects)).
That values follow module priorities is our reading of "class modules"; the pages we
read do not state a precedence of their own.

**Clan.** Settings are given per role (`roles.client.settings`) or per machine
(`roles.client.machines.<name>.settings`); "per-machine settings merge on top of
role-wide settings, so you only need to specify what's different"
([services intro](https://clan.lol/docs/26.05/guides/services/intro-to-services-revised)).
The page does not say which wins when both give the same single value.

**Ariadne.**

```toml
# users/alice/on/laptop.toml
[git]
editor = "nano"
```

Layers are fixed: default < set < own file < the user's file for one machine. A set
that contains another beats it; two sets that do not contain each other and disagree
are an error (`conflict`) until something above both decides. An own file overriding
its set is legitimate and appears in the graph as a deviation, so a reviewer can see
every machine that differs from its sets. Lists can be `union` (each layer adds), and
there is no `mkForce`: slots are read-only options with one writer, the compiler.

## 3. See where a value comes from

**Plain NixOS.** The module system records every definition with its file:
`options.<path>.definitionsWithLocations` in `nix repl` (or `nixos-option`) lists them.
It does not say why a module was imported, or which priority made one win; for that
you read the modules.

**den.** It can draw diagrams of what reaches each machine, and each aspect records its
structural origin (`meta.aspect-chain`) ([den](https://den.denful.dev/),
[aspects reference](https://den.denful.dev/reference/aspects)). We did not find a
command that explains one value layer by layer; it may exist in pages we did not read.

**Clan.** We did not find a provenance tool in the pages read.

**Ariadne.**

```
$ ariadne explain laptop git.editor
git.editor for alice on laptop = "nano"
  · 0  "nano"   default
  · 1  "vim"    set base (attached in hosts/laptop/host.toml)
  · 2  "hx"     users/alice/user.toml
  ✓ 3  "nano"   users/alice/on/laptop.toml
```

Values written in Nix show the attribute and line. `ariadne graph HOST` shows every
active node with the path that reaches it, and `ariadne diff REV` shows what a change
does to each machine before it is applied. This only covers slots: an ordinary NixOS
option set inside a half is not in the graph.

## 4. A client/server service across machines

A binary cache runs on one machine; the others use it and need its name and port.

**Plain NixOS.** Copy the server's name and port into every client, or read them from
the other configuration (`self.nixosConfigurations.desktop.config.services.nix-serve.port`),
which evaluates the other machine too. Nothing warns if two machines run the server or
none does.

**den.** The pages we read describe several hosts sharing aspects and hosts forming a
fleet in one scope tree, but no dedicated role feature; we could not verify how a
client would read a server's values.

**Clan.** This is Clan's home ground. A service instance has roles; machines join them
by name or tag, and a service's `perInstance` receives `roles`, so a client can read
`roles.server.machines` and their settings
([authoring guide](https://clan.lol/docs/26.05/guides/services/community),
[services intro](https://clan.lol/docs/26.05/guides/services/intro-to-services-revised)):

```nix
inventory.instances.cache = {
  module.name = "cache";              # a clan service with server and client roles
  roles.server.machines.desktop = { };
  roles.client.tags = [ "laptop" ];
};
```

Clan also ships a library of such services, generates their secrets (`clan vars`) and
deploys them (`clan machines update`). Ariadne's roles were taken from this idea.

**Ariadne.** Roles live in a set; the service's modules stay general:

```toml
# sets/cache.toml
[roles.server]
use = ["cache-server"]

[roles.client]
many = true
use = ["cache-client"]

[roles.client.from.cache-client]
server = { role = "server" }                             # the holder's name
port = { role = "server", slot = "cache-server.port" }   # its value, as it decides it

# hosts/desktop/host.toml           # hosts/laptop/host.toml
[take]                              [take]
cache = "server"                    cache = "client"
```

Two machines taking `server` is `role_ambiguous`; none, `role_missing`. A read comes
from the other machine's spec, not from its NixOS evaluation, so building one machine
evaluates no other; the price is that only slots can be read, not values computed in
NixOS (an address the server derives at build time, for example). Ariadne has no
library of services: you write both primitives.

## 5. Adopt an existing configuration

**Plain NixOS.** There is nothing to adopt; this is where everyone starts.

**den and Clan.** Existing modules can be imported as class modules of an aspect (den)
or as a machine's modules (Clan), and migrated piece by piece. Neither, in the pages we
read, tracks how much of a configuration is still unmigrated.

**Ariadne.** Each machine's existing configuration becomes a `legacy` node:

```nix
# hosts/desktop/default.nix
{ lib }: { name = "desktop-local"; kind = "legacy"; legacyOf = [ "desktop" ]; nixos = ./configuration.nix; }
```

It is mounted as it is (any `specialArgs`, `imports`, `mkForce`), but it is a node of
the graph: visible, cuttable, refused on machines outside `legacyOf`, and its lines of
code are counted as debt. With conformance on, every `.nix` file in the repository has
to be part of a primitive, a legacy node or a recorded pending entry, and the recorded
debt can only go down. Primitives are then carved out of the legacy node one at a time.

## What Ariadne does not do

- **Secrets.** No secret management of any kind. Use sops-nix or agenix inside a
  primitive. Clan has this built in.
- **Deployment and provisioning.** No remote builds, no `switch` over SSH, no install
  or disk partitioning. Use `nixos-rebuild`, deploy-rs, colmena or Clan.
- **Many machines.** It is used on a handful of machines. Every `check` and guarded edit
  evaluates the spec of every machine (not their full NixOS systems), and that cost has
  not been measured at tens or hundreds.
- **Other platforms.** It produces NixOS and Home Manager modules only; den and Clan
  also target nix-darwin, and den other home managers.
- **Maturity.** One real user configuration, no community, no stable release.
  Interfaces may change before 1.0 (the graph document is versioned so tools can tell).
- **Free-form Nix in the spec.** Slots must be declared with a type before they can be
  given a value, which is more ceremony than writing an option in a module; that is the
  price of checking and explaining them.
- **A library.** There are no ready-made primitives or services to install.

## What is and is not new

We have not surveyed every NixOS framework, and we do not claim that any idea here is
new. Cuts at any depth resemble den's `excludes`, roles come from Clan, and option
provenance is part of the module system. [rhizome.nix](https://github.com/PsychoLlama/rhizome.nix)
("a typed graph layer above the Nix module system") attacks a similar problem with
typed facts and a tree of instances; we only read its README. What Ariadne puts
together is a fixed set of layers that `explain` can show, cuts by reachability with
fragments that follow their origin, modules that cannot see the machine, legacy debt
that can only go down, and a CLI that edits the spec and checks every machine before
keeping the edit.

## Sources

Read on 2026-12-22:

- den, home: <https://den.denful.dev/>
- den, aspects reference: <https://den.denful.dev/reference/aspects>
- den, policies: <https://den.denful.dev/explanation/policies>
- Clan 26.05, inventory reference: <https://clan.lol/docs/26.05/reference/options/clan_inventory>
- Clan 26.05, introduction to services: <https://clan.lol/docs/26.05/guides/services/intro-to-services-revised>
- Clan 26.05, authoring a service: <https://clan.lol/docs/26.05/guides/services/community>
- rhizome.nix README: <https://github.com/PsychoLlama/rhizome.nix>
- NixOS modules (`mkForce`, `mkDefault`, `disabledModules`): the NixOS manual,
  "Writing NixOS Modules", <https://nixos.org/manual/nixos/stable/#sec-writing-modules>
