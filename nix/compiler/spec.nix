# Spec files: checking one file against the catalog, the set files, and the node table.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, ... }:
let
  inherit (builtins) attrNames attrValues concatMap elem filter head isAttrs isString;
  inherit (self) M fileKinds fileOf setFile fileKindOf err names arrow isNameList nameList
    catalog checkFile checkSets nodesOf walk containsOf setData;
in
{
  # Spec files: checks one file and returns { errors; values; use; off; }.
  # `nodes` knows every node name (sets, primitives, owned nodes).
  checkFile = { kind, file, data, byName, nodes, where }:
    let
      accepts = fileKinds.${kind}.accepts;
      e = code: err code file;
      own = removeAttrs data fileKinds.${kind}.frame;
      listKey = k:
        lib.optional (data ? ${k} && !(isNameList data.${k})) (e "type" (M "compiler.not_a_name_list" { inherit file; key = k; }))
        ++ map (n: e "unknown" (M "compiler.unknown_node" { inherit file; key = k; name = n; known = names (attrNames nodes); }))
          (filter (n: !(nodes ? ${n})) (nameList (data.${k} or null)));
      # A node a primitive owns comes only with its origin (DESIGN §2.2): `use` may not
      # name it (`off` may).
      owned = filter (n: (nodes.${n}.node or null) == "owned") (nameList (data.use or null));
      ownedInUse = map (n: e "owned_in_use" (M "compiler.owned_in_use" { inherit file; name = n; kind = nodes.${n}.kind; origin = nodes.${n}.origin; })) owned;
      frame =
        listKey "use" ++ ownedInUse ++ listKey "off"
        ++ lib.optional (kind == "set" && data ? description && !(isString data.description))
          (e "type" (M "compiler.description_not_text" { inherit file; key = "description"; }));
      ofPrimitive = np: vals:
        if !(byName ? ${np}) then {
          errors = [ (e "unknown" (M "compiler.unknown_primitive" { inherit file; name = np; known = names (attrNames byName); })) ];
          values = { };
        }
        else if !(isAttrs vals) then {
          errors = [ (e "shape" (M "compiler.not_a_table" { inherit file; name = np; })) ];
          values = { };
        }
        else
          let
            prim = byName.${np};
            ofSlot = h: v:
              let s = prim.slots.${h} or null; in
              if s == null then
                { errors = [ (e "unknown" (M "compiler.unknown_slot" { inherit file; primitive = np; slot = h; known = names (attrNames prim.slots); })) ]; }
              else if !(elem s.scope accepts) then
                { errors = [ (e "scope" (M "compiler.wrong_scope" { inherit file; primitive = np; slot = h; scope = s.scope; goes = where (fileKindOf s.scope); })) ]; }
              else if !(s.type.check v) then
                { errors = [ (e "type" (M "compiler.wrong_type" { inherit file; primitive = np; slot = h; type = s.type.description; })) ]; }
              else
                { errors = [ ]; value = { ${h} = v; }; };
            checked = lib.mapAttrsToList ofSlot vals;
          in {
            errors = concatMap (x: x.errors) checked;
            values = { ${np} = lib.foldl' (a: x: a // (x.value or { })) { } checked; };
          };
      perPrimitive = lib.mapAttrsToList ofPrimitive own;
    in {
      errors = frame ++ concatMap (x: x.errors) perPrimitive;
      values = lib.foldl' (a: x: a // x.values) { } perPrimitive;
      use = filter (n: nodes ? ${n} && !(elem n owned)) (nameList (data.use or null));
      off = filter (n: nodes ? ${n}) (nameList (data.off or null));
    };
  # Set files, checked even when nobody uses them.
  checkSets = { byName, nodes, setData }:
    let
      checked = lib.mapAttrs (s: data: checkFile { kind = "set"; file = setFile s; inherit data byName nodes; where = fileOf { }; }) setData;
      setNodes = lib.mapAttrs (_: c: { node = "set"; inherit (c) use off; }) checked;
      allNodes = nodes // setNodes;
      stretch = p: lib.drop (lib.lists.findFirstIndex (x: x == lib.last p) 0 p) p;
      owns = s: cyc: head cyc == s && s == head (lib.sort (a: b: a < b) (lib.init cyc));
      cyclesOf = s:
        let w = walk { nodes = allNodes; roots = [ { name = s; file = setFile s; } ]; cuts = [ ]; }; in
        map (cyc: err "cycle" (setFile s) (M "compiler.cycle" { file = setFile s; name = s; path = arrow cyc; }))
          (lib.unique (filter (owns s) (map stretch (filter (c: lib.all (n: setNodes ? ${n}) c) w.cycles))));
      clashes = map (s: err "catalog" (setFile s) (M "compiler.name_clash" { file = setFile s; name = s; }))
        (filter (s: byName ? ${s}) (attrNames checked));
    in {
      inherit checked;
      nodes = allNodes;
      contains = containsOf checked;
      errors = concatMap (s: checked.${s}.errors) (attrNames checked) ++ concatMap cyclesOf (attrNames checked) ++ clashes;
    };

  # Primitive and owned nodes, by name.
  nodesOf = cat: lib.listToAttrs (concatMap (p:
    [ (lib.nameValuePair p.name (p // { node = "primitive"; })) ]
    ++ map (o: lib.nameValuePair o.id (o // { node = "owned"; })) (attrValues p.owns)
  ) (filter (p: p ? name) cat));
}
