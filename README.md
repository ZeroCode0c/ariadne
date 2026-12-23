# Ariadne

**English** · [Español](README.es.md)

[![ci](https://github.com/ZeroCode0c/ariadne/actions/workflows/ci.yml/badge.svg)](https://github.com/ZeroCode0c/ariadne/actions/workflows/ci.yml)
![Nix flake](https://img.shields.io/badge/nix-flake-5277C3)
[![MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**A configuration compiler for NixOS flakes: general modules written once, the
differences between machines and users as checked data, and a graph that says what
each machine is made of and why.**

- **No `if host == …` in modules.** A module never sees the machine or the user; what
  depends on them is a typed slot, filled from data.
- **Switching off is cutting a node.** `off = ["git/aliases"]` on one machine, at any
  depth, without touching the shared set and without `mkForce`.
- **Every value says where it comes from.** `ariadne explain laptop git.editor` lists
  each layer and marks the one that wins.
- **Machines that depend on each other.** A client reads its server's name and port
  from a role; moving the server is one line.
- **Edits that check themselves.** `ariadne spec` writes a change only if every
  machine still compiles, and warns when a shared file would change more machines than
  you meant.

## The problem

A NixOS flake for several machines grows by accretion. One tool ends up spread over
several files (the package here, its alias in the shell module, its group in the
user's), differences between machines become `if host == "…"` or `lib.mkIf` inside
modules that should be general, overriding a shared module on one machine takes
`mkForce` or `disabledModules`, and the only way to know what a machine has and why is
to read every module that could touch it. Ariadne moves the per-machine part out of
the modules into data that the compiler checks and can explain.

## Core ideas

- **Primitives with halves.** A primitive is a directory: `default.nix` declares its
  name, its kind (`package`, `program`, `service`, `policy`, `setting`, `fact`) and its
  *slots* (each with a type and a scope: `host`, `user` or `user@host`); `nixos.nix`
  and `home.nix` are its system and Home Manager halves. A primitive can own
  *fragments* (what it puts into another tool, such as aliases in the shell) that come
  and go with it.
- **Sets.** A named group of primitives and other sets, with values. A machine role
  ("workstation") and an ecosystem ("docker") are both sets. Machines and users `use`
  them.
- **On means reachable; cuts by path.** A node is on for a machine if it is reachable
  from what the machine uses. `off` cuts a node at any depth, in the file of whoever
  uses the set; whatever was reachable only through it goes too, and nothing else
  changes.
- **The nearest decides, and `explain` shows it.** Default < set < the machine's or
  user's own file < the user's file for one machine. Two sets that disagree are an
  error, not an accident of list order. `union` lists add up across layers, and `keys`
  maps key by key: a file that gives one key adds it to the rest.
- **The uniform is invisible.** The graph records only differences: which machine cuts
  a node or overrides a set's value (a *deviation*), and it suggests tidying up (a node
  every user of a set cuts, a set nobody uses).
- **Roles between machines.** A set declares roles (`server`, `client`); a machine
  `take`s one; a slot reads its value from whoever holds a role. Two servers, or none,
  is an error.
- **Legacy adoption.** An existing per-machine module enters the graph as one `legacy`
  node, mounted as it is: visible, cuttable, bounded to its machines and counted as
  debt that can only go down.
- **Nix or TOML.** The spec is TOML files (`hosts/<H>/host.toml`, `users/<U>/user.toml`,
  `users/<U>/on/<H>.toml`, `sets/<S>.toml`), the same tree as a Nix attrset, or both.
  They are one level: a value both give differently is an error, not a hidden
  precedence.
- **Guarded edits as operations.** `ariadne spec` edits the TOML (keeping comments),
  evaluates again and undoes the edit if any machine breaks. Each edit also exists as a
  canonical *op*, recorded in commit trailers, so tools can replay edits and tell which
  ones commute.

The output is ordinary NixOS and Home Manager modules: you still build with
`nixos-rebuild`, and options outside the slots work as always.

## Quick start

```sh
mkdir machines && cd machines
nix flake init -t github:ZeroCode0c/ariadne#compiler   # 2 machines, 1 user, 4 primitives
git init && git add -A                       # flakes only see files Git knows
nix run . -- check                           # desktop: ok, laptop: ok
nix run . -- graph laptop                    # what laptop has, each value with its source
nix run . -- explain laptop git.editor       # every layer, the winner marked
nix run . -- explain laptop cache-client.server   # "desktop", read from a role
nix run . -- spec off host:desktop git/aliases    # the diff of the edit; --yes writes it
git commit -qm init
sed -i 's/port = 5001 /port = 5002 /' hosts/desktop/host.toml
nix run . -- diff HEAD                       # what that does to each machine
```

The [template's README](templates/compiler/README.md) walks through what each step
shows. In a flake of your own:

```nix
c = ariadne.lib.compiler { lib = nixpkgs.lib; root = ./.; primitives = [ ./modules/git ]; };
nixosConfigurations.desktop = nixpkgs.lib.nixosSystem { modules = [ (c.nixos "desktop") ]; };
# Home Manager: (c.home "desktop" "alice")
ariadne.graph = c.graph [ "desktop" ];
```

## Commands

`ariadne [--flake PATH] [--lang CODE] <command> …`. Every command has a `--json` form
whose documents are fixed by the [contract](docs/SPEC.md).

| Command | What it does |
|---|---|
| `graph [HOST [PRIMITIVE]]`, `graph --sets` | the machines, what each has with every value and its source, the sets and who uses them |
| `check` | errors and warnings per machine; exit 1 on any error |
| `explain HOST P.S [--user U]` | one value and every layer that gives it, the winner marked |
| `spec OP TARGET …` | edits the spec (`set`, `unset`, `add`, `remove`, `attach`, `detach`, `off`, `on`; sets and roles: `new-set`, `rm-set`, `describe`, `take`, `untake`; `spec batch` for several); prints the diff, and with `--yes` writes it only if the flake still compiles |
| `ops REV`, `ops REV1..REV2`, `ops commutes`, `ops infer` | the edits recorded in commits, whether they reproduce each commit, whether two edits commute, and the edits of uncommitted changes |
| `diff REV1 [REV2]`, `diff --graphs A B` | what a change does to each machine and user: nodes on and off, values with the layer on each side, roles, new and fixed errors |
| `commands` | the subcommands and cache paths, for front ends that wrap Ariadne |

## Status

**Experimental.** It runs one real configuration of several machines and has an
extensive test suite (the compiler's rules checked exhaustively where that is
possible, property tests for the Nix source and for ops), but it has no other users
yet and its interfaces may change before 1.0. The graph document is versioned
(schema 2), so readers can refuse a schema they do not know. Ariadne does **not**
manage secrets, deploy or provision machines, and it has not been tried with tens of
machines. See [how it compares](docs/COMPARISON.md) with plain modules, den and Clan.

## Documentation

- [docs/DESIGN.md](docs/DESIGN.md): why it is the way it is (in Spanish:
  [DESIGN.es.md](docs/DESIGN.es.md)).
- [docs/SPEC.md](docs/SPEC.md): the contract: files, rules, errors, the graph document
  and every command.
- [docs/COMPARISON.md](docs/COMPARISON.md): the same tasks with plain NixOS modules,
  den, Clan and Ariadne.
- [templates/compiler](templates/compiler/README.md): the example above.
- [CHANGELOG.md](CHANGELOG.md).

## Development

```sh
nix flake check -L        # compiler tests, pytest and the template's spec
nix flake check -L --no-write-lock-file ./templates/compiler --override-input ariadne "path:$PWD"
python -m pytest -q       # the CLI's tests on their own
```

The CLI is Python with no dependencies beyond the standard library; it calls `nix`.
Messages are in English and Spanish (`ariadne/i18n/`), and a test checks that both
catalogs have the same keys.

## License

[MIT](LICENSE).
