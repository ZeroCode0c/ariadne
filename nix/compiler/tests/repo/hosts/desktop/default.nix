# What is left of desktop that is not a primitive yet, as one legacy node.
{ lib }:
{
  name = "desktop-local";
  kind = "legacy";
  description = "desktop's own leftovers, mounted as they are.";
  legacyOf = [ "desktop" ];
  nixos = ./config.nix;
}
