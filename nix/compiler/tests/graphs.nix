# The graphs of the fixture repos (SPEC §1.2), for the graph's JSON Schema
# (docs/graph.schema.json) and the CLI. `fixtures` are written to tests/fixtures by
# tools/make-graph-fixture.sh, and the suite checks they are up to date; the others
# have paths outside their root (not stable), so only the pytest suite reads them live.
{ lib }:
let
  mk = args: import ../. ({ inherit lib; language = "en"; namespace = "t"; } // args);
  repoPrims = [ ./repo/modules/engine ./repo/modules/tui ];
  rolePrims = [ ./repo-roles/modules/beacon ./repo-roles/modules/viewer ];
  keysPrims = [ ./repo-keys/modules/palette ./repo-keys/modules/ports ];
  fixtures = {
    # the CLI's fixture: tests/fixtures/graph.json
    repo = (mk { root = ./repo; primitives = repoPrims; }).graph [ "desktop" "laptop" ];
    # a legacy node, with conformance
    legacy = (mk {
      root = ./repo; primitives = repoPrims ++ [ ./repo/hosts/desktop ];
      conformance = { modules = [ ./repo/modules ./repo/legacy ./repo/hosts ]; pending = ./repo/pending-legacy.toml; };
    }).graph [ "desktop" "laptop" ];
    # roles, from TOML and from Nix (repo-roles/spec.nix)
    roles = (mk { root = ./repo-roles; primitives = rolePrims; spec = ./repo-roles/spec.nix; }).graph [ "desktop" "laptop" "media-box" "nas" "tv" ];
    # maps merged key by key (merge = "keys"), from TOML and Nix (repo-keys/spec.nix)
    keys = (mk { root = ./repo-keys; primitives = keysPrims; spec = ./repo-keys/spec.nix; }).graph [ "desktop" "laptop" ];
  };
in
{
  inherit fixtures;
  live = fixtures // {
    nix-only = (mk { root = ./nix-only; primitives = repoPrims; spec = ./nix-only/spec.nix; }).graph [ "desktop" "laptop" ];
    twice = (mk { root = ./repo; primitives = repoPrims; spec = ./nix-only/spec.nix; }).graph [ "desktop" "laptop" ];
    with-errors = (mk { root = ./repo; primitives = repoPrims; spec = { hosts.desktop.engine.nope = 1; }; }).graph [ "desktop" "nowhere" ];
  };
}
