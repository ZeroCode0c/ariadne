{ config, ... }:
{ out = "${config.t.viewer.server}:${toString config.t.viewer.port}"; }
