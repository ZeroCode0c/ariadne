{ lib }:
{
  name = "ports";
  kind = "service";
  description = "Named ports a machine opens.";
  slots.open = {
    scope = "host";
    type = lib.types.attrsOf lib.types.port;
    default = { web = 80; };
    merge = "keys";
    description = "Port per service.";
  };
}
