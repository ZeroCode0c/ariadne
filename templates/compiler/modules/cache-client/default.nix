# The other half: use a binary cache. Where it is gets read from the role, never
# copied into each client.
{ lib }:
{
  name = "cache-client";
  kind = "policy";
  description = "Uses another machine's binary cache.";
  slots = {
    server = { scope = "host"; type = lib.types.str; description = "Host name of the cache."; };
    port = { scope = "host"; type = lib.types.port; description = "Port of the cache."; };
  };
}
