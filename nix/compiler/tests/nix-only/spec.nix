# The fixture repo (../repo) written in Nix only: the same spec as its TOML files.
# A function of `{ lib }`, which the compiler's `spec` argument also accepts.
{ lib }:
{
  hosts.desktop = {
    users = [ "alice" ];
    use = [ "studio" ];
    off = [ "tui/aliases" ];
  };
  hosts.laptop.users = [ "alice" ];

  users.alice.use = [ "studio" ];

  sets = {
    base.use = [ "tui" ];
    old = { description = "Nobody uses this."; use = [ "tui" ]; };
    studio = {
      description = "Tools for the studio.";
      use = [ "engine" "base" ];
      engine.extra = [ "gimp" ];
    };
  };
}
