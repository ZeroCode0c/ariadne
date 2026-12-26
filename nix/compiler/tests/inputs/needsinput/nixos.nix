# Needs `inputs.tool` outright, and reads `inputs.maybe` defensively: only the first is a
# requirement the instance has to satisfy.
{ inputs, ... }:
{
  out = "${toString inputs.tool} ${toString (inputs.maybe or "none")}";
}
