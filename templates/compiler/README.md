# An Ariadne example: two machines, one user

Two NixOS machines (`desktop`, `laptop`) and one user (`alice`), written with
[Ariadne](https://github.com/ZeroCode0c/ariadne). It is small on purpose: four
primitives, two sets, one cut and one relationship between the machines.

```
modules/                 the general side: what each piece is and which slots it has
  packages/              package   lists of nixpkgs names that add up (merge = "union")
  git/                   program   name, email, editor; owns the fragment git/aliases
  cache-server/          service   nix-serve on a port
  cache-client/          policy    uses a cache at server:port
sets/base.toml           packages + git, with a few values
sets/cache.toml          roles: `server` runs the cache, `client`s read where it is
hosts/<H>/host.toml      what each machine uses, cuts, takes and decides
users/alice/user.toml    what is alice's on every machine
users/alice/on/laptop.toml   alice on laptop only
ariadne.nix              the list of primitives (the compiler call)
flake.nix                plain nixosSystem + Home Manager around it
hardware.nix             a stand-in: replace it with your hardware-configuration.nix
```

## Try it

Flakes only see files Git knows, so start a repository first. The CLI needs `nix`
on `PATH`; `nix run .` is the `ariadne` the flake pins.

```sh
git init && git add -A
nix run . -- check                          # desktop: ok, laptop: ok
nix run . -- graph                          # one line per machine, and where each set is used
nix run . -- graph laptop                   # what laptop has, each value with where it comes from
nix run . -- explain laptop git.editor      # default < set base < user.toml < on/laptop.toml
nix run . -- explain laptop cache-client.server   # "desktop", read from the role
nix run . -- spec off host:desktop git/aliases    # prints the edit; --yes writes it
```

What to look at:

- **The nearest decides.** `git.editor` is `nano` by default, `vim` in `sets/base.toml`,
  `hx` in alice's `user.toml` and `nano` again in `users/alice/on/laptop.toml`. `explain`
  lists the four layers and marks the winner. A file that overrides its set is not an
  error: `graph laptop` shows it as a deviation.
- **A cut by path.** `laptop` has `off = ["git/aliases"]`: git stays, its aliases go,
  only there. The aliases are declared next to git (`modules/git/aliases/`), not in a
  shell module, so cutting git would take them along too.
- **Lists add up.** `packages.system` on desktop is `curl` and `git` from the set plus
  `htop` from its own file.
- **A role between machines.** `desktop` takes `cache = "server"` and sets its port to
  5001; `laptop` takes `client` and reads both the server's name and its port. Nothing
  on laptop names desktop. Commit, change the port and ask what that does:

  ```sh
  git commit -qm init
  sed -i 's/port = 5001 /port = 5002 /' hosts/desktop/host.toml
  nix run . -- diff HEAD      # changes cache-server.port on desktop, cache-client.port on laptop
  ```

  Swapping `server` and `client` in the two `[take]` tables moves the cache; `diff`
  shows every node and value that moves with it.
- **Errors are caught before anything builds.** Make both machines take `server` and
  `check` reports `role_ambiguous`; remove alice's `email` and it reports the missing
  value on both machines.

To build a machine for real, replace `hardware.nix` with each machine's own hardware
configuration, then `nixos-rebuild switch --flake .#desktop` as usual: the compiler
produces ordinary NixOS and Home Manager modules.

This example leaves out what a real cache needs: a signing key. Keys are secrets, and
Ariadne does not manage secrets; use sops-nix or agenix in a primitive of its own.

## Next

- Add a primitive: a directory under `modules/` with `default.nix` (name, kind, slots)
  and `nixos.nix` and/or `home.nix`, then list it in `ariadne.nix`.
- Prefer writing the spec in Nix? Pass `spec = ./spec.nix;` to the compiler, with the
  same tree (`hosts.desktop.use = [ … ]`); both sources can be mixed.
- Adopting an existing configuration? Wrap each machine's current modules in a
  `legacy` node and carve primitives out of it over time.

Reference: the [design](https://github.com/ZeroCode0c/ariadne/blob/main/docs/DESIGN.md)
and the [contract](https://github.com/ZeroCode0c/ariadne/blob/main/docs/SPEC.md).
