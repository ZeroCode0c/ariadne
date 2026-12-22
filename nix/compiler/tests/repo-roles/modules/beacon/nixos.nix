{ config, ... }:
{ served = "port ${toString config.t.beacon.port} for ${builtins.concatStringsSep "," config.t.beacon.viewers}"; }
