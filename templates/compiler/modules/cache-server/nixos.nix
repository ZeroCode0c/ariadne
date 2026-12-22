{ config, ... }:
{
  services.nix-serve = {
    enable = true;
    port = config.ariadne.cache-server.port;
    openFirewall = true;
  };
}
