# Ariadne

**English** · [Español](README.es.md)

A configuration compiler for NixOS flakes, and a CLI over the graph it produces.

You write general modules (*primitives*) once, and say per machine, per user and in
named *sets* which ones are on and with which values (spec files in TOML, Nix or both). Ariadne checks
the spec when the flake evaluates, turns it into NixOS and Home Manager modules, and
publishes a graph of what each machine is made of and why. The `ariadne` CLI shows that
graph (`graph`, `check`, `explain`), compares two graphs or two revisions of the flake
(`diff`) and edits the spec behind it (`spec`), keeping an edit only if the flake still
compiles and warning when a shared file would change more machines than meant. `ops`
reads the edits recorded in commits (canonical, versioned ops in `Ariadne-Op:` trailers)
and tells which ones commute; `commands` lists all of them for front ends such as nixctl.

**Status: experimental.** The interfaces may change. Contract: [docs/SPEC.md](docs/SPEC.md);
design: [docs/DESIGN.md](docs/DESIGN.md).

```nix
# flake.nix
c = ariadne.lib.compiler { lib = nixpkgs.lib; root = ./.; primitives = [ ./modules/foo ]; };
nixosConfigurations.desktop = nixpkgs.lib.nixosSystem { modules = [ (c.nixos "desktop") ]; };
ariadne.graph = c.graph [ "desktop" ];
```

MIT license.
