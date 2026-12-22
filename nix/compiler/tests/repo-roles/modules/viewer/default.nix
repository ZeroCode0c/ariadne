{ lib }:
{
  name = "viewer";
  kind = "program";
  description = "Connects to the group's beacon.";
  slots.server = { scope = "host"; type = lib.types.str; description = "Host of the beacon."; };
  slots.port = { scope = "host"; type = lib.types.int; description = "Port of the beacon."; };
}
