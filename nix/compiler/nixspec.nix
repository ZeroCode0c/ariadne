# Nix as a spec source (SPEC §2.6): the compiler's `spec` argument holds the same tree as
# the TOML files, and both merge as the same level, file by file.
#
#   spec = { hosts.<H> = { users; use; off; <primitive>.<slot> = …; };
#            users.<U> = { use; off; <primitive>.<slot> = …; on.<H> = { … }; };
#            sets.<S> = { description; use; off; <primitive>.<slot> = …; }; };
#
# The Nix side of each file is checked on its own (its errors name the attribute), and
# only what passes joins the TOML side, so the checks of the merged data never report
# a Nix mistake as a TOML one. Lists of names and `union` slots join, `keys` maps key
# by key; a `single` slot (or a map key) both sides give with different values is
# `source_conflict` (the TOML value stays, so the rest still resolves). Layers keep
# where each value came from.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, root, spec, ... }:
let
  inherit (builtins) attrNames concatMap elem filter isAttrs isFunction isList isPath isString toJSON;
  inherit (self) M err fileOf setFile fileKinds nameList isNameList isUnion isKeys relative catalog nodesOf checkFile
    nixSpec nixPath specTree posIn nixLabel checkNix mergeFile mergeSets mergeSources sourceNix
    nixLayers tomlExists specFilesOf nixDoc setData specSets roleTakes;
  sections = [ "hosts" "users" "sets" ];
  attrsIn = x: if isAttrs x then lib.filterAttrs (_: isAttrs) x else { };
in
{
  # The `spec` argument: an attrset, or a path to a .nix file that returns one (or a
  # function `{ lib }: { … }`). null when the flake writes only TOML.
  nixSpec =
    let
      v = if spec == null then null else if isPath spec || isString spec then import spec else spec;
    in
    if isFunction v then v { inherit lib; } else v;
  nixPath = if spec != null && (isPath spec || isString spec) then relative spec else null;

  # Where an attribute is written: { path; line; } (path relative to root), or null.
  posIn = attrs: name:
    let p = if isAttrs attrs then builtins.unsafeGetAttrPos name attrs else null; in
    if p == null then null else { path = relative p.file; inherit (p) line; };

  # The parts of a spec tree that have the right shape, and errors for the rest.
  specTree = sp:
    let
      label = if nixPath != null then nixPath else "spec";
      raw = if isAttrs sp then sp else { };
      shapeOf = attr: x: lib.optional (!(isAttrs x))
        (err "shape" label (M "compiler.nix.not_an_entry" { where = attr; }));
      users = attrsIn (raw.users or { });
    in {
      inherit raw;
      hosts = attrsIn (raw.hosts or { });
      inherit users;
      sets = attrsIn (raw.sets or { });
      on = u: attrsIn (users.${u}.on or { });
      errors =
        if sp == null then [ ]
        else if !(isAttrs sp) then [ (err "shape" label (M "compiler.nix.not_a_spec" { file = label; })) ]
        else
          map (k: err "shape" label (M "compiler.nix.unknown_key" { file = label; key = k; }))
            (filter (k: !(elem k sections)) (attrNames raw))
          ++ concatMap (sec: let x = raw.${sec} or { }; in
               if !(isAttrs x) then shapeOf sec x
               else concatMap (n: shapeOf "${sec}.${n}" x.${n}) (attrNames x)) sections
          ++ concatMap (u: let o = users.${u}.on or { }; in
               if !(isAttrs o) then shapeOf "users.${u}.on" o
               else concatMap (h: shapeOf "users.${u}.on.${h}" o.${h}) (attrNames o)) (attrNames users);
    };

  # How a Nix entry is named in messages: its attribute and where it is written.
  nixLabel = attr: pos:
    if pos != null && pos.path != null then M "compiler.nix.where" { inherit attr; file = "${pos.path}${lib.optionalString (pos.line != null) ":${toString pos.line}"}"; }
    else M "compiler.nix.where_inline" { inherit attr; };

  # Checks the Nix side of one file like a file of that kind; `clean` keeps only what
  # passes. `where` names, for a scope error, the attribute the slot goes in.
  checkNix = { kind, attr, label, data, byName, nodes, where }:
    let
      framed = removeAttrs data (lib.optional (kind == "host") "users" ++ lib.optional (kind == "user") "on");
      c = checkFile { inherit kind byName nodes where; file = label; data = framed; };
      usersOk = isNameList (data.users or null);
    in {
      errors = c.errors
        ++ lib.optional (kind == "host" && data ? users && !usersOk)
          (err "type" label (M "compiler.users_not_list" { file = label; key = "users"; }));
      clean = c.values
        // lib.optionalAttrs (data ? use) { inherit (c) use; }
        // lib.optionalAttrs (data ? off) { inherit (c) off; }
        // lib.optionalAttrs (kind == "host" && usersOk) { inherit (data) users; }
        // lib.optionalAttrs (kind == "set" && isString (data.description or null)) { inherit (data) description; }
        # Roles (roles.nix) are checked on the merged data, like their TOML side.
        // lib.optionalAttrs (kind == "host" && data ? take) { inherit (data) take; }
        // lib.optionalAttrs (kind == "set") (lib.getAttrs (filter (k: data ? ${k}) [ "roles" "from" ]) data);
    };

  # Joins the TOML side of a file with the clean Nix side. A broken TOML value is kept
  # as it is, so the usual checks report it against its file. A role's part (roles.nix)
  # joins the same way, one level down (`frame` its keys, `prefix` its place).
  mergeFile = { kind, file, label, toml, nix, byName, frame ? fileKinds.${kind}.frame, prefix ? "" }:
    if nix == null then { data = toml; errors = [ ]; conflicts = [ ]; }
    else
      let
        # Frame keys that take one value, and those that are tables (roles.nix): `take`
        # and `from` join key by key at that depth, `roles` part by part.
        scalars = [ "description" "many" ];
        tableKeys = { take = 1; from = 2; };
        lists = filter (k: !(elem k scalars) && !(tableKeys ? ${k}) && k != "roles") frame;
        listOf = k:
          if !(toml ? ${k}) then nix.${k}
          else if !(nix ? ${k}) || !(isNameList toml.${k}) then toml.${k}
          else lib.unique (toml.${k} ++ nix.${k});
        keyConflict = ref: t: n: err "source_conflict" file (M "compiler.nix.key_conflict" {
          ref = "${prefix}${ref}"; inherit file; toml = toJSON t; where = label; nix = toJSON n;
        });
        scalarOf = k: {
          value = toml.${k} or nix.${k};
          errors = lib.optional (toml ? ${k} && nix ? ${k} && toml.${k} != nix.${k}) (
            if k == "description" && kind == "set" && prefix == "" then
              err "source_conflict" file (M "compiler.nix.description_conflict" {
                set = lib.removeSuffix ".toml" (baseNameOf file); inherit file; where = label;
              })
            else keyConflict k toml.${k} nix.${k});
        };
        tableOf' = k:
          let
            t = toml.${k} or { }; n = nix.${k} or { };
            leaves = depth: x: path:
              if depth == 0 || !(isAttrs x) then [ { inherit path; value = x; } ]
              else concatMap (a: leaves (depth - 1) x.${a} (path ++ [ a ])) (attrNames x);
            clash = filter (l: lib.hasAttrByPath l.path t && lib.attrByPath l.path null t != l.value) (leaves tableKeys.${k} n [ ]);
          in
          if !(isAttrs t) || !(isAttrs n) then { value = if toml ? ${k} then t else n; errors = [ ]; }
          else {
            value = lib.recursiveUpdateUntil (path: _: _: builtins.length path >= tableKeys.${k}) n t;
            errors = map (l: keyConflict (lib.concatStringsSep "." ([ k ] ++ l.path)) (lib.attrByPath l.path null t) l.value) clash;
          };
        rolesOf =
          let t = toml.roles or { }; n = nix.roles or { }; in
          if !(isAttrs t) || !(isAttrs n) then { value = if toml ? roles then t else n; errors = [ ]; }
          else
            let
              both = filter (r: n ? ${r} && isAttrs t.${r} && isAttrs n.${r}) (attrNames t);
              parts = lib.genAttrs both (r: mergeFile {
                inherit kind file label byName; toml = t.${r}; nix = n.${r};
                frame = [ "use" "description" "many" "from" ]; prefix = "${prefix}roles.${r}.";
              });
            in {
              value = n // t // lib.mapAttrs (_: x: x.data) parts;
              errors = concatMap (r: parts.${r}.errors) both;
            };
        framePart = lib.genAttrs (filter (k: toml ? ${k} || nix ? ${k}) lists) listOf;
        others = lib.genAttrs (filter (k: !(elem k lists) && (toml ? ${k} || nix ? ${k})) frame)
          (k: if elem k scalars then scalarOf k else if k == "roles" then rolesOf else tableOf' k);
        ownT = removeAttrs toml frame;
        ownN = removeAttrs nix frame;
        slotOf = np: h:
          let
            t = ownT.${np}.${h}; n = ownN.${np}.${h}; s = byName.${np}.slots.${h};
            # A `keys` map joins key by key; a key both give differently is the conflict.
            clash = filter (k: n ? ${k} && n.${k} != t.${k}) (attrNames t);
          in
          if isUnion s && isList t && isList n then { value = lib.unique (t ++ n); }
          else if isKeys s && isAttrs t && isAttrs n then {
            value = n // t;
            conflicts = map (k: keyConflict "${np}.${h}.${k}" t.${k} n.${k}) clash;
          }
          else if t == n then { value = t; }
          else {
            value = t;
            conflicts = [ (err "source_conflict" file (M "compiler.nix.conflict" {
              ref = "${prefix}${np}.${h}"; inherit file; toml = toJSON t; where = label; nix = toJSON n;
            })) ];
          };
        tableOf = np:
          if !(ownN ? ${np}) then { value = ownT.${np}; }
          else if !(ownT ? ${np}) then { value = ownN.${np}; }
          else if !(isAttrs ownT.${np}) || !(byName ? ${np}) then { value = ownT.${np}; }
          else
            let
              both = filter (h: ownN.${np} ? ${h} && byName.${np}.slots ? ${h}) (attrNames ownT.${np});
              joined = lib.genAttrs both (slotOf np);
            in {
              value = ownN.${np} // ownT.${np} // lib.mapAttrs (_: x: x.value) joined;
              conflicts = concatMap (h: map (error: { ref = "${np}.${h}"; inherit error; }) (joined.${h}.conflicts or [ ])) both;
            };
        tables = lib.genAttrs (lib.unique (attrNames ownT ++ attrNames ownN)) tableOf;
        conflicts = concatMap (np: tables.${np}.conflicts or [ ]) (attrNames tables);
      in {
        data = lib.mapAttrs (_: x: x.value) tables // framePart // lib.mapAttrs (_: x: x.value) others;
        errors = map (c: c.error) conflicts ++ concatMap (k: others.${k}.errors) (attrNames others);
        conflicts = lib.unique (map (c: c.ref) conflicts);
      };

  # The sets of both sides, merged. `origins.<s>` says where each part came from.
  mergeSets = { catalog, sets, spec }:
    let
      tree = specTree spec;
      prims = filter (p: p ? name) catalog;
      byName = lib.listToAttrs (map (p: lib.nameValuePair p.name p) prims);
      names = lib.unique (attrNames sets ++ attrNames tree.sets);
      nodes = nodesOf catalog // lib.genAttrs names (_: { node = "set"; use = [ ]; off = [ ]; });
      one = s:
        let
          file = setFile s;
          attr = "sets.${s}";
          pos = posIn (tree.raw.sets or null) s;
          label = nixLabel attr pos;
          raw = tree.sets.${s} or null;
          checked = if raw == null then null else checkNix {
            kind = "set"; inherit attr label byName nodes; data = raw;
            where = k: { host = "hosts.<host>"; user = "users.<user>"; "user@host" = "users.<user>.on.<host>"; }.${k};
          };
          toml = sets.${s} or { };
          m = mergeFile { kind = "set"; inherit file label toml byName; nix = if checked == null then null else checked.clean; };
        in {
          inherit (m) data;
          errors = (if checked == null then [ ] else checked.errors) ++ m.errors;
          origin = { inherit file attr pos toml raw; inherit (m) conflicts; nix = if checked == null then null else checked.clean; };
        };
      all = lib.genAttrs names one;
    in {
      sets = lib.mapAttrs (_: x: x.data) all;
      origins = lib.mapAttrs (_: x: x.origin) all;
      errors = concatMap (s: all.${s}.errors) names;
    };

  # What `diagnose` reads: its arguments with the Nix spec merged in. Without a spec,
  # the data stays as it came. `origins` feeds the layers (`fromFile`, `fromSets`).
  mergeSources = given:
    let
      sp = given.spec or null;
      tree = specTree sp;
      host = given.host;
      catalog = given.catalog;
      prims = filter (p: p ? name) catalog;
      byName = lib.listToAttrs (map (p: lib.nameValuePair p.name p) prims);
      ms = mergeSets { inherit catalog; sets = given.sets or { }; spec = sp; };
      # Role parts (`<set>/<role>`, roles.nix) are nodes too: a host may cut one.
      parts = lib.listToAttrs (concatMap (s: let rs = ms.sets.${s}.roles or { }; in
        lib.optionals (isAttrs rs) (map (r: lib.nameValuePair "${s}/${r}" { node = "set"; role = r; set = s; use = [ ]; off = [ ]; }) (attrNames rs))
      ) (attrNames ms.sets));
      nodes = nodesOf catalog // lib.mapAttrs (_: _: { node = "set"; use = [ ]; off = [ ]; }) ms.sets // parts;
      whereFor = user: k: { host = "hosts.${host}"; user = "users.${user}"; "user@host" = "users.${user}.on.${host}"; }.${k};
      onlyUser = let us = attrNames given.users; in if builtins.length us == 1 then builtins.head us else "<user>";
      side = { kind, file, attr, pos, raw, toml, user ? onlyUser }:
        let
          label = nixLabel attr pos;
          checked = if raw == null then null else checkNix {
            inherit kind attr label byName nodes; data = raw; where = whereFor user;
          };
          nix = if checked == null then null else checked.clean;
          m = mergeFile { inherit kind file label toml nix byName; };
        in {
          inherit (m) data;
          errors = (if checked == null then [ ] else checked.errors) ++ m.errors;
          origin = { inherit file attr pos toml nix; raw = if raw == null then null else raw; inherit (m) conflicts; };
        };
      hostSide = side {
        kind = "host"; file = fileOf { inherit host; } "host"; attr = "hosts.${host}";
        pos = posIn (tree.raw.hosts or null) host; raw = tree.hosts.${host} or null; toml = given.hostData;
      };
      userNames = lib.unique (attrNames given.users ++ nameList (hostSide.origin.nix.users or null));
      userSides = lib.genAttrs userNames (u:
        let
          t = given.users.${u} or { };
          fileOf' = fileOf { inherit host; user = u; };
        in {
          user = side {
            kind = "user"; file = fileOf' "user"; attr = "users.${u}"; user = u;
            pos = posIn (tree.raw.users or null) u; raw = tree.users.${u} or null; toml = t.data or { };
          };
          "user@host" = side {
            kind = "user@host"; file = fileOf' "user@host"; attr = "users.${u}.on.${host}"; user = u;
            pos = posIn (tree.users.${u}.on or null) host; raw = (tree.on u).${host} or null; toml = t.dataOnHost or { };
          };
        });
    in {
      hostData = hostSide.data;
      users = lib.mapAttrs (_: x: { data = x.user.data; dataOnHost = x."user@host".data; }) userSides;
      sets = ms.sets;
      errors = tree.errors ++ ms.errors ++ hostSide.errors
        ++ concatMap (u: userSides.${u}.user.errors ++ userSides.${u}."user@host".errors) userNames;
      origins = {
        host = hostSide.origin;
        users = lib.mapAttrs (_: x: { user = x.user.origin; "user@host" = x."user@host".origin; }) userSides;
        sets = ms.origins;
      };
    };

  # A layer's source when the value comes from Nix: the attribute and where it is written.
  sourceNix = o: np: h:
    let p = posIn (if o.raw != null then o.raw.${np} or null else null) h; at = if p != null then p else o.pos; in {
      kind = "nix";
      path = if at != null then at.path else nixPath;
      line = if at != null then at.line else null;
      attr = "${o.attr}.${np}.${h}";
    };

  # The layers one file (or set) gives a slot, split by side: TOML, Nix or both. `mk`
  # builds a layer from a value and a source. Both sides with one value: the Nix layer
  # and the TOML one, the TOML one winning (it is what the tools write). A conflict
  # keeps only the TOML layer (the error says the rest).
  nixLayers = { o, vals, np, h, mk, tomlSource, tomlFirst }:
    let
      ref = "${np}.${h}";
      t = o.toml.${np} or null;
      n = if o.nix == null then null else o.nix.${np} or null;
      hasT = isAttrs t && t ? ${h};
      hasN = isAttrs n && n ? ${h};
      nl = mk n.${h} (sourceNix o np h);
      tl = mk t.${h} tomlSource;
    in
    if !(vals ? ${h}) then [ ]
    else if hasT && hasN && !(elem ref o.conflicts) then (if tomlFirst then [ tl nl ] else [ nl tl ])
    else if hasN && !hasT then [ (mk vals.${h} (sourceNix o np h)) ]
    else [ (mk vals.${h} tomlSource) ];

  # For the graph: whether a TOML spec file exists, and the files of a spec entry.
  tomlExists = file: builtins.pathExists (root + "/${file}");
  specFilesOf = o: { toml = if tomlExists o.file then o.file else null; nix = if o.nix == null then null else o.attr; };
  # The Nix side of a file, as the CLI needs it to refuse editing what Nix decides.
  nixDoc = o: lib.optionalAttrs (o.nix != null) {
    ${o.file} = {
      inherit (o) attr;
      path = if o.pos != null then o.pos.path else nixPath;
      line = if o.pos != null then o.pos.line else null;
      use = o.nix.use or [ ];
      off = o.nix.off or [ ];
      values = removeAttrs o.nix [ "use" "off" "users" "description" "take" "roles" "from" ];
    } // lib.optionalAttrs (o.nix ? users) { inherit (o.nix) users; }
      # So `spec` can refuse to edit in TOML what Nix decides (SPEC §1.4): a host's take, a set's description.
      // lib.optionalAttrs (o.nix ? take && builtins.isAttrs o.nix.take) { take = roleTakes o.nix; }
      // lib.optionalAttrs (o.nix ? description) { inherit (o.nix) description; };
  };

  # Every set, both sides merged: what the graph lists.
  specSets = mergeSets { inherit catalog; sets = setData; spec = nixSpec; };
}
