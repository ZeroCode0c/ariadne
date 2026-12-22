# The Nix side of repo-roles (SPEC §2.6, §2.7): two hosts that exist only here, and a
# set `party` like watch, written in Nix. nas holds `party`'s server; tv is a viewer.
{
  hosts.nas = { users = [ ]; use = [ "party" ]; take.party = "server"; beacon.viewers = [ "guest" ]; };
  hosts.tv = { users = [ ]; use = [ "party" ]; take.party = "viewer"; };
  sets.party = {
    description = "Watch together, from Nix.";
    use = [ "viewer" ];
    from.viewer = { server.role = "server"; port = { role = "server"; slot = "beacon.port"; }; };
    roles.server = { use = [ "beacon" ]; beacon.port = 7100; };
    roles.viewer.many = true;
  };
}
