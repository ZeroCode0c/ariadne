# Reachability: what a list of roots turns on, under cuts; and which sets contain which.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, ... }:
let
  inherit (builtins) attrValues concatStringsSep elem filter;
  inherit (self) setFile names walk containsOf;
in
{
  # Reachability. `roots` = [ { name; file; } ], `cuts` = what the attacher cuts: names,
  # or { name; by; } with `by` the file that declares the cut.
  # Walks sets (their `use`, under their own `off`) and primitives (their owned nodes).
  # A node reached by several paths keeps the first; a node is reached if at least one
  # path to it passes no cut. Returns
  #   reached.<name> = { via; file; }   cutHits = [ { name; via; file; by; } ]   cycles
  # (`file` = where the path started, `by` = the file whose `off` stopped it.)
  walk = { nodes, roots, cuts }:
    let
      childrenOf = n:
        let x = nodes.${n}; in
        if x.node == "set" then { names = x.use; cuts = map (c: { name = c; by = setFile n; }) x.off; }
        else if x.node == "primitive" then { names = map (o: o.id) (attrValues x.owns); cuts = [ ]; }
        else { names = [ ]; cuts = [ ]; };
      norm = c: if builtins.isString c then { name = c; by = null; } else c;
      key = n: cs: n + "|" + concatStringsSep "," (lib.sort (a: b: a < b) (map (c: "${c.name}@${toString c.by}") cs));
      visit = file: state: { name, path, cs }:
        let hit = lib.findFirst (c: c.name == name) null cs; in
        if hit != null then
          state // { cutHits = state.cutHits ++ [ { inherit name file; inherit (hit) by; via = path ++ [ name ]; } ]; }
        else if elem name path then
          state // { cycles = state.cycles ++ [ (path ++ [ name ]) ]; }
        else if elem (key name cs) state.keys then state
        else
          let
            ch = childrenOf name;
            here = path ++ [ name ];
            state' = state // {
              keys = state.keys ++ [ (key name cs) ];
              reached = state.reached // lib.optionalAttrs (!(state.reached ? ${name})) { ${name} = { via = here; inherit file; }; };
            };
          in
          lib.foldl' (visit file) state' (map (c: { name = c; path = here; cs = lib.unique (cs ++ ch.cuts); }) ch.names);
      start = { keys = [ ]; reached = { }; cutHits = [ ]; cycles = [ ]; };
    in
    lib.foldl' (st: r: visit r.file st { name = r.name; path = [ ]; cs = map norm cuts; }) start (filter (r: nodes ? ${r.name}) roots);

  # Every set a set contains, transitively (ignoring cuts): who is "nearer" in §5.
  containsOf = sets:
    let
      go = seen: s:
        if elem s seen || !(sets ? ${s}) then seen
        else lib.foldl' go (seen ++ [ s ]) sets.${s}.use;
    in
    lib.mapAttrs (s: _: lib.remove s (go [ ] s)) sets;
}
