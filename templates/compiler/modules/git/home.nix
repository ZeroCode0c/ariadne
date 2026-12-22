{ config, ... }:
let cfg = config.ariadne.git; in
{
  programs.git = {
    enable = true;
    settings = {
      user = { inherit (cfg) name email; };
      core.editor = cfg.editor;
    };
  };
}
