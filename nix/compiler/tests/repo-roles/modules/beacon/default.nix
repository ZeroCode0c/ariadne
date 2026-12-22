{ lib }:
{
  name = "beacon";
  kind = "service";
  description = "A server the viewers of a group connect to.";
  slots.port = { scope = "host"; type = lib.types.int; default = 8999; description = "Port it listens on."; };
  slots.viewers = { scope = "host"; type = lib.types.listOf lib.types.str; default = [ ]; description = "Hosts allowed in."; };
}
