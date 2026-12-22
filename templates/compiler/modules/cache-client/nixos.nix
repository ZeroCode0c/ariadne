{ config, ... }:
let cfg = config.ariadne.cache-client; in
{
  # A real cache also needs its signing key in trusted-public-keys: that is a secret
  # on the server, and Ariadne does not manage secrets (use sops-nix or agenix).
  nix.settings.extra-substituters = [ "http://${cfg.server}:${toString cfg.port}" ];
}
