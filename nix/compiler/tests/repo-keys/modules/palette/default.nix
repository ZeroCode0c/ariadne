{ lib }:
{
  name = "palette";
  kind = "setting";
  description = "A colour scheme per application.";
  # Merged key by key: a file that names one application adds it to the defaults.
  slots.apps = {
    scope = "user";
    type = lib.types.attrsOf lib.types.str;
    default = { panel = "plain"; };
    merge = "keys";
    description = "Scheme per application.";
  };
}
