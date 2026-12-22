# The system half. It sees only its slots: never the machine's name or the user's.
{ config, pkgs, lib, ... }:
{
  environment.systemPackages = map (n: lib.getAttrFromPath (lib.splitString "." n) pkgs) config.ariadne.packages.system;
}
