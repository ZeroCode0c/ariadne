# An existing module, as it was: it asks for a specialArg and imports another file.
{ username, ... }:
{
  imports = [ ./extra.nix ];

  legacyOut = "legacy for ${username}";
}
