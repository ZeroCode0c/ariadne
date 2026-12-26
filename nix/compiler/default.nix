# The configuration compiler (SPEC §2; design and philosophy: docs/DESIGN.es.md).
# A flake is one instance: it brings its primitives and spec files; this checks them
# and turns them into modules and into the graph `ariadne graph|check|explain|spec`
# reads (SPEC §1).
#
# The graph: hosts and users *use* nodes (sets, primitives); sets contain nodes;
# primitives own fragments and effects. A node is on for whoever uses it iff it is
# reachable from what they use, after removing the nodes they cut (`off`), at any
# depth. Values: the nearest decides (own file > a set > the sets it includes >
# default); two sets that do not contain each other and disagree are a conflict.
#
# A primitive is a directory:
#   default.nix          `{ lib }: { name; kind; description; slots; owns?; needs?; }`
#   nixos.nix, home.nix  its system and user halves (both optional)
#   <owned>/nixos.nix, <owned>/home.nix   halves of each node it owns (`owns`)
# A legacy node (kind "legacy", legacy.nix) wraps an existing module instead:
#   default.nix          `{ lib }: { name; kind = "legacy"; legacyOf = [ "<host>" ]; nixos = ./config.nix; }`
#
# Usage, in a flake:
#   c = ariadne.lib.compiler { lib = nixpkgs.lib; root = ./.; namespace = "my"; language = "es";
#                              primitives = [ ./modules/services/docker-engine … ]; };
#   NixOS: (c.nixos "H")   Home Manager: (c.home "H" "user")   ariadne.graph = c.graph [ "H" … ];
{ lib
, root
, primitives
, language ? "en"
, namespace ? "ariadne"
  # Optional: { modules = [ ./modules ]; pending = ./pending.toml; } (DESIGN §8). Every
  # .nix file under `modules` is part of a primitive or listed in `pending` with its
  # intended kind and its debt, which can only go down.
, conformance ? null
  # Flake inputs the halves may use, chosen by the instance (e.g. { inherit (inputs) ags; }).
  # Halves receive them as `inputs`; nothing else from specialArgs reaches them.
, inputs ? { }
  # Optional: the spec in Nix, an attrset or a path to a .nix file that returns one, with
  # the same tree as the TOML files (SPEC §2.6). It merges with them as the same level.
, spec ? null
}:
let
  args = { inherit lib root primitives language namespace conformance inputs spec; };
  # The compiler is split by area (docs/CONTRACT.md has the map and who owns each file).
  # Every part is `{ lib, self, <args>…, ... }: { <names> }`; `self` holds the names of
  # all parts together, so a part reaches another's through it. A name may be defined
  # by one part only.
  files = [ ./common.nix ./catalog.nix ./conformance.nix ./spec.nix ./walk.nix ./resolve.nix ./load.nix ./modules.nix ./graph.nix ]
    ++ [ ./legacy.nix ]
    ++ [ ./nixspec.nix ]
    ++ [ ./roles.nix ];
  parts = map (f: { inherit f; names = import f (args // { inherit self; }); }) files;
  self = lib.foldl' (acc: p: acc // p.names) { } parts;
  defined = builtins.concatMap (p: map (n: { inherit n; f = baseNameOf p.f; }) (builtins.attrNames p.names)) parts;
  twice = builtins.filter (d: lib.count (x: x.n == d.n) defined > 1) defined;
in
if twice != [ ] then
  throw "ariadne compiler: names defined in more than one part: ${lib.concatMapStringsSep ", " (d: "${d.n} (${d.f})") twice}"
else
{
  inherit (self) catalog diagnose resolve validateCatalog wrap nixosModule homeModule graph load debtOf leakCheck
    legacyDebtOf askedInputs;
  # A declaration as the compiler reads it (what `catalog` holds), for tests and tools.
  declare = self.normalizePrimitive;

  nixos = host: self.nixosModule { inherit (self) catalog; inherit host; resolved = self.resolve (self.load host); };
  home = host: user: self.homeModule { inherit (self) catalog; inherit host user; resolved = self.resolve (self.load host); };
}
