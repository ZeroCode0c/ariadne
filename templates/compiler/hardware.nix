# Stand-in for each machine's hardware-configuration.nix, so the example evaluates.
# Replace it with the real one (or bring it in as a `legacy` node, docs/DESIGN.md §12).
{ ... }:
{
  boot.loader.grub.devices = [ "nodev" ];
  fileSystems."/" = { device = "/dev/disk/by-label/nixos"; fsType = "ext4"; };
  system.stateVersion = "25.11";
}
