# The user half (Home Manager).
{ config, pkgs, lib, ... }:
{
  home.packages = map (n: lib.getAttrFromPath (lib.splitString "." n) pkgs) config.ariadne.packages.user;
}
