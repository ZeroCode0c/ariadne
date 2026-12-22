# Nix as a spec source (SPEC §2.6): the compiler's `spec` argument holds the same tree as
# the TOML files, and both merge as the same level, file by file.
#
#   spec = { hosts.<H> = { users; use; off; <primitive>.<slot> = …; };
#            users.<U> = { use; off; <primitive>.<slot> = …; on.<H> = { … }; };
#            sets.<S> = { description; use; off; <primitive>.<slot> = …; }; };
#
# The Nix side of each file is checked on its own (its errors name the attribute), and
# only what passes joins the TOML side, so the checks of the merged data never report
# a Nix mistake as a TOML one. Lists of names and `union` slots join; a `single` slot
# both sides give with different values is `source_conflict` (the TOML value stays,
# so the rest still resolves). Layers keep where each value came from.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, root, spec, ... }:
let
  inherit (builtins) attrNames concatMap elem filter isAttrs isFunction isList isPath isString toJSON;
  inherit (self) M err fileOf setFile fileKinds nameList isNameList isUnion relative catalog nodesOf checkFile
    nixSpec nixPath specTree posIn nixLabel checkNix mergeFile mergeSets mergeSources sourceNix
    nixLayers tomlExists specFilesOf nixDoc setData specSets;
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
        // lib.optionalAttrs (kind == "set" && isString (data.description or null)) { inherit (data) description; };
    };

  # Joins the TOML side of a file with the clean Nix side. A broken TOML value is kept
  # as it is, so the usual checks report it against its file.
  mergeFile = { kind, file, label, toml, nix, byName }:
    if nix == null then { data = toml; errors = [ ]; conflicts = [ ]; }
    else
      let
        frame = fileKinds.${kind}.frame;
        lists = filter (k: k != "description") frame;
        listOf = k:
          if !(toml ? ${k}) then nix.${k}
          else if !(nix ? ${k}) || !(isNameList toml.${k}) then toml.${k}
          else lib.unique (toml.${k} ++ nix.${k});
        framePart = lib.genAttrs (filter (k: toml ? ${k} || nix ? ${k}) lists) listOf
          // lib.optionalAttrs (toml ? description || nix ? description) { description = toml.description or nix.description; };
        descConflict = kind == "set" && toml ? description && nix ? description && toml.description != nix.description;
        ownT = removeAttrs toml frame;
        ownN = removeAttrs nix frame;
        slotOf = np: h:
          let t = ownT.${np}.${h}; n = ownN.${np}.${h}; s = byName.${np}.slots.${h}; in
          if isUnion s && isList t && isList n then { value = lib.unique (t ++ n); }
          else if t == n then { value = t; }
          else {
            value = t;
            conflict = err "source_conflict" file (M "compiler.nix.conflict" {
              ref = "${np}.${h}"; inherit file; toml = toJSON t; where = label; nix = toJSON n;
            });
          };
        tableOf = np:
          if !(ownN ? ${np}) then { value = ownT.${np}; }
          else if !(ownT ? ${np}) then { value = ownN.${np}; }
          else if !(isAttrs ownT.${np}) then { value = ownT.${np}; }
          else
            let
              both = filter (h: ownN.${np} ? ${h}) (attrNames ownT.${np});
              joined = lib.genAttrs both (slotOf np);
            in {
              value = ownN.${np} // ownT.${np} // lib.mapAttrs (_: x: x.value) joined;
              conflicts = concatMap (h: lib.optional (joined.${h} ? conflict) { ref = "${np}.${h}"; error = joined.${h}.conflict; }) both;
            };
        tables = lib.genAttrs (lib.unique (attrNames ownT ++ attrNames ownN)) tableOf;
        conflicts = concatMap (np: tables.${np}.conflicts or [ ]) (attrNames tables);
      in {
        data = lib.mapAttrs (_: x: x.value) tables // framePart;
        errors = map (c: c.error) conflicts
          ++ lib.optional descConflict (err "source_conflict" file (M "compiler.nix.description_conflict" {
            set = lib.removeSuffix ".toml" (baseNameOf file); inherit file; where = label;
          }));
        conflicts = map (c: c.ref) conflicts;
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
      nodes = nodesOf catalog // lib.mapAttrs (_: _: { node = "set"; use = [ ]; off = [ ]; }) ms.sets;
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
      values = removeAttrs o.nix [ "use" "off" "users" "description" ];
    } // lib.optionalAttrs (o.nix ? users) { inherit (o.nix) users; };
  };

  # Every set, both sides merged: what the graph lists.
  specSets = mergeSets { inherit catalog; sets = setData; spec = nixSpec; };
}
