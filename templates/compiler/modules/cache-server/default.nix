# One half of a relationship between machines: a binary cache. Which machine runs it
# is not written here; sets/cache.toml gives it to whoever takes the `server` role.
{ lib }:
{
  name = "cache-server";
  kind = "service";
  description = "Serves this machine's Nix store over HTTP (nix-serve).";
  slots.port = { scope = "host"; type = lib.types.port; default = 5000; description = "Port it listens on."; };
}
