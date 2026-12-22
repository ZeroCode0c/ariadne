# A package primitive: lists of nixpkgs names. `union` lists add up across every layer
# (sets, the machine, the user), so nobody overwrites anybody.
{ lib }:
{
  name = "packages";
  kind = "package";
  description = "Packages from nixpkgs, by name.";
  slots = {
    system = {
      scope = "host";
      type = lib.types.listOf lib.types.str;
      default = [ ];
      merge = "union";
      description = "System packages (environment.systemPackages).";
    };
    user = {
      scope = "user";
      type = lib.types.listOf lib.types.str;
      default = [ ];
      merge = "union";
      description = "The user's packages (home.packages), on every machine that hosts them.";
    };
  };
}
