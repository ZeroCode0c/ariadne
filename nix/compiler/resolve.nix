# Resolution: the layers of each slot (the nearest decides), every check of one host and its users (`diagnose`), and `resolve`.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, ... }:
let
  inherit (builtins) attrNames concatMap elem filter head length toJSON;
  inherit (self) files M fileOf setFile fileKindOf err warn format names arrow isNameList
    isUnion isKeys nameList catalog leaks validateCatalog conformanceReport checkFile checkSets
    nodesOf walk sourceDefault sourceFile sourceSet fromSets fromFile resolveSlot diagnose
    resolve setData mergeSources nixLayers roleSets roleView roleHostsWith roleTakes;
in
{
  sourceDefault = { kind = "default"; };
  sourceFile = path: { kind = "file"; inherit path; };
  sourceSet = s: r: { kind = "set"; set = s; via = r.via; attached_in = r.file; path = setFile s; };

  # What the reached sets give a slot (level 1), each with the set it came from.
  # `origins` (from `mergeSources`) splits a value by side, TOML or Nix (nixspec.nix).
  fromSets = cs: origins: reached: np: h:
    concatMap (s:
      nixLayers {
        o = origins.${s}; vals = cs.checked.${s}.values.${np} or { }; inherit np h; tomlFirst = true;
        tomlSource = sourceSet s reached.${s};
        mk = value: source: { level = 1; inherit value; set = s; source = sourceSet s reached.${s} // source // { kind = "set"; }; };
      }
    ) (filter (n: cs.checked ? ${n}) (attrNames reached));
  fromFile = level: rev: o: np: h:
    nixLayers {
      inherit o np h; vals = rev.values.${np} or { }; tomlFirst = false;
      tomlSource = sourceFile o.file;
      mk = value: source: { inherit level value source; };
    };

  # Joins a slot's layers. Union: all add up. Single: the nearest decides; among sets, a
  # set beats the sets it contains; two that do not contain each other and disagree,
  # with no file above them, are a conflict. Keys: the same rule for each key of a map,
  # among the layers that give that key (`decide`), so every layer adds its keys.
  resolveSlot = { cs, np, h, s, layersIn, ownFile }:
    let
      # The rule of the nearest, over `ls` (the layers that give the value or key) and
      # `valueOf` (what each gives): the winner, the nearest sets, the file above them.
      decide = ls: valueOf:
        let
          fromSetsL = filter (a: a.level == 1) ls;
          dominated = a: lib.any (b: b.set != a.set && elem a.set (cs.contains.${b.set} or [ ])) fromSetsL;
          nearestSets = filter (a: !(dominated a)) fromSetsL;
          fileLayers = filter (a: a.level > 1) ls;
          topFile = if fileLayers == [ ] then null else lib.last (lib.sort (a: b: a.level < b.level) fileLayers);
          setValues = lib.unique (map valueOf nearestSets);
        in {
          inherit nearestSets topFile setValues;
          conflict = topFile == null && length setValues > 1;
          winner =
            if topFile != null then topFile
            else if nearestSets != [ ] then head nearestSets
            else lib.findFirst (a: a.level == 0) null ls;
        };
      # Each layer numbered, so a key's winner is named by its place.
      layers = lib.imap0 (i: a: a // { i = i; }) (
        lib.optional (s ? default) { level = 0; value = s.default; source = sourceDefault; }
        ++ lib.sort (a: b: a.level < b.level) layersIn);
      union = isUnion s;
      keys = isKeys s;
      one = decide layers (a: a.value);
      # Keys: a value that is not a map (a broken default; files are type-checked) gives no keys.
      mapOf = a: if builtins.isAttrs a.value then a.value else { };
      allKeys = lib.sort (x: y: x < y) (lib.unique (concatMap (a: attrNames (mapOf a)) layers));
      perKey = lib.genAttrs allKeys (k: decide (filter (a: mapOf a ? ${k}) layers) (a: a.value.${k}));
      keysOf = a: filter (k: perKey.${k}.winner.i == a.i) allKeys;
      # A file deciding against its sets is a deviation, not a warning (DESIGN §5).
      deviates = d: valueOf: d.topFile != null && d.nearestSets != [ ] && !(elem (valueOf d.topFile) d.setValues);
      deviationOf = d: valueOf: {
        ref = "${np}.${h}"; value = valueOf d.topFile; set_value = valueOf (head d.nearestSets);
        set = (head d.nearestSets).set; file = d.topFile.source.path;
      };
      conflictError = ref: d: valueOf: err "conflict" ownFile (M "compiler.conflict" {
        inherit ref; values = lib.concatMapStringsSep ", " (a: "${a.set} = ${toJSON (valueOf a)}") d.nearestSets; file = ownFile;
      });
      clean = a: removeAttrs a [ "set" "i" ];
    in {
      defined = layers != [ ];
      value =
        if layers == [ ] then null
        else if union then lib.unique (concatMap (a: a.value) layers)
        else if keys then lib.mapAttrs (k: d: d.winner.value.${k}) perKey
        else one.winner.value;
      layers =
        if keys then map (a: let ks = keysOf a; in clean a // { wins = ks != [ ]; keys = ks; }) layers
        else map (a: clean a // { wins = union || a.i == one.winner.i; }) layers;
      deviations =
        if union then [ ]
        else if keys then concatMap (k: let d = perKey.${k}; v = a: a.value.${k}; in
          lib.optional (deviates d v) (deviationOf d v // { key = k; })) allKeys
        else lib.optional (deviates one (a: a.value)) (deviationOf one (a: a.value));
      errors =
        if union then [ ]
        else if keys then concatMap (k: let d = perKey.${k}; in
          lib.optional d.conflict (conflictError "${np}.${h}.${k}" d (a: a.value.${k}))) allKeys
        else lib.optional one.conflict (conflictError "${np}.${h}" one (a: a.value));
    };

  # diagnose: the pure function the tests exercise. Reads no file and never throws.
  #   host       the host's name        hostData   contents of its host.toml
  #   users      { <u> = { data = user.toml; dataOnHost = on/<host>.toml; }; }
  #   sets       { <s> = contents of sets/<s>.toml; }
  #   loadErrors errors from loading (missing files)
  #   spec       the Nix spec (the compiler's `spec`, normalized), merged as the same level
  #   others     { <host> = its host spec, both sources merged; } for roles (default:
  #              every host on disk or in the Nix spec)
  diagnose = { catalog, host, hostData, users, sets ? { }, loadErrors ? [ ], spec ? null, others ? null }@given:
    let
      merged = mergeSources given;
      hostData = merged.hostData;
      users = merged.users;
      loadErrors = (given.loadErrors or [ ]) ++ merged.errors;
      prims = filter (p: p ? name) catalog;
      byName = lib.listToAttrs (map (p: lib.nameValuePair p.name p) prims);
      baseNodes = nodesOf catalog;
      cs = roleSets { inherit byName setData hostData; } (checkSets { inherit byName setData; nodes = baseNodes // lib.mapAttrs (_: _: { node = "set"; use = [ ]; off = [ ]; }) setData; });
      roles = roleView {
        inherit catalog host hostData byName cs hostTree perUser hostFile;
        sets = setData;
        origins = merged.origins.sets;
        others = (if others == null then roleHostsWith spec else others) // { ${host} = hostData; };
        isOn = np: hostOn np || anyUserOn np;
      };
      setData = merged.sets;
      nodes = cs.nodes;
      hostFile = fileOf { inherit host; } "host";
      onlyUser = if length (attrNames users) == 1 then head (attrNames users) else "<user>";
      hostUsers = nameList (hostData.users or null);

      frame =
        lib.optional (!(hostData ? users))
          (err "missing" hostFile (M "compiler.no_users" { file = hostFile; key = "users"; }))
        ++ lib.optional (hostData ? users && !(isNameList hostData.users))
          (err "type" hostFile (M "compiler.users_not_list" { file = hostFile; key = "users"; }));

      revHost = checkFile {
        kind = "host"; file = hostFile; data = hostData; inherit byName nodes;
        where = fileOf { inherit host; user = onlyUser; };
      };
      hostRoots = map (n: { name = n; file = hostFile; }) revHost.use;
      cutsBy = by: map (name: { inherit name by; });
      hostCuts = cutsBy hostFile revHost.off;
      hostTree = walk { inherit nodes; roots = hostRoots; cuts = hostCuts; };
      hostReached = hostTree.reached;
      kindOfNode = n: let x = nodes.${n}; in if x.node == "set" then (if x ? role then "role" else "set") else if x.node == "owned" then x.kind else "primitive";
      levelOfNode = n: nodes.${n}.level or "host";
      # A user switches home halves: a node with one is the user's to bring or cut, even
      # when it also has a system half (which only the host's `use` turns on).
      hasHome = n: nodes.${n} ? home;
      isPrimLike = n: (nodes.${n}.node or "") != "set";
      # On at host level: reached, and not a set.
      hostOn = n: hostReached ? ${n} && isPrimLike n;

      deadCuts = file: rev: tree: map (n: warn file (M "compiler.dead_cut" { inherit file; name = n; }))
        (filter (n: !(lib.any (c: c.name == n) tree.cutHits)) rev.off);

      # Host-scope slots: default < reached sets (nearest decides) < host file.
      hostDetail = lib.mapAttrs (np: p:
        lib.mapAttrs (h: s: resolveSlot {
          inherit cs np h s;
          ownFile = hostFile;
          layersIn = fromSets cs merged.origins.sets hostReached np h ++ roles.layers hostReached np h ++ fromFile 2 revHost merged.origins.host np h;
        }) (lib.filterAttrs (_: s: s.scope == "host") p.slots)
      ) byName;
      hostValues = lib.mapAttrs (_: lib.mapAttrs (_: r: r.value)) hostDetail;

      slotErrors = detail: concatMap (np: concatMap (h: detail.${np}.${h}.errors) (attrNames detail.${np})) (attrNames detail);
      deviationsOf = detail: concatMap (np: concatMap (h: detail.${np}.${h}.deviations) (attrNames detail.${np})) (attrNames detail);

      missing = isOn: where: detail: concatMap (np:
        lib.optionals (isOn np) (concatMap (h:
          lib.optional (!detail.${np}.${h}.defined)
            (err "missing" (where np h) (M "compiler.missing_value" { file = where np h; primitive = np; inherit host; ref = "${np}.${h}"; }))
        ) (attrNames detail.${np}))
      ) (attrNames detail);

      # `needs`: every node that is on needs its dependencies on at the same place.
      needsErrors = file: level: isOn: concatMap (np:
        map (m: err "dependency" file (M "compiler.dependency" { inherit file host; node = np; needs = m; }))
          (filter (m: !(isOn m)) byName.${np}.needs)
      ) (filter (n: isOn n && byName.${n}.level == level) (attrNames byName));

      # A spec for a primitive that is off has no effect.
      dead = file: rev: isOn: concatMap (np:
        lib.optional (!(isOn np) && (rev.values.${np} or { }) != { })
          (warn file (M "compiler.dead_spec" { inherit file host; primitive = np; slots = names (attrNames rev.values.${np}); }))
      ) (attrNames rev.values);

      ofUser = u: spec:
        let
          where = fileOf { inherit host; user = u; };
          fileU = where "user";
          fileUH = where "user@host";
          revU = checkFile { kind = "user"; file = fileU; data = spec.data or { }; inherit byName nodes where; };
          revUH = checkFile { kind = "user@host"; file = fileUH; data = spec.dataOnHost or { }; inherit byName nodes where; };
          ownRoots = map (n: { name = n; file = fileU; }) revU.use ++ map (n: { name = n; file = fileUH; }) revUH.use;
          ownCuts = revU.off ++ revUH.off;
          ownCutsBy = cutsBy fileU revU.off ++ cutsBy fileUH revUH.off;
          tree = walk { inherit nodes; roots = hostRoots ++ ownRoots; cuts = hostCuts ++ ownCutsBy; };
          ownTree = walk { inherit nodes; roots = ownRoots; cuts = hostCuts ++ ownCutsBy; };
          reached = tree.reached;
          on = n: isPrimLike n && reached ? ${n} && (hasHome n || hostOn n);

          # A user cuts only what has a home half (DESIGN §4.3).
          cutsHost = concatMap (f: map (n: err "scope" f (M "compiler.user_cuts_host" { file = f; name = n; host_file = hostFile; }))
            (filter (n: isPrimLike n && !(hasHome n)) (if f == fileU then revU.off else revUH.off))) [ fileU fileUH ];

          # What their own sets bring at host level is a requirement, not an order.
          nodeRequirements = map (n:
            let r = ownTree.reached.${n}; in
            err "requirement" r.file (M "compiler.node_requirement" { file = r.file; node = n; path = arrow r.via; inherit host; host_file = hostFile; })
          ) (filter (n: isPrimLike n && !(hasHome n) && !(hostOn n)) (attrNames ownTree.reached));
          valueRequirements = concatMap (s:
            concatMap (np:
              concatMap (h:
                let
                  sl = byName.${np}.slots.${h};
                  asked = cs.checked.${s}.values.${np}.${h};
                  has = hostValues.${np}.${h};
                  # Union: every item there; keys: every key there with that value.
                  met =
                    if isUnion sl then lib.all (x: elem x has) asked
                    else if isKeys sl && builtins.isAttrs asked && builtins.isAttrs has then lib.all (k: has ? ${k} && has.${k} == asked.${k}) (attrNames asked)
                    else has == asked;
                  r = ownTree.reached.${s};
                in
                lib.optional (sl.scope == "host" && !met)
                  (err "requirement" r.file (M "compiler.requirement" {
                    file = r.file; set = s; path = arrow r.via; ref = "${np}.${h}"; asked = toJSON asked; inherit host; has = toJSON has; host_file = hostFile;
                  }))
              ) (attrNames cs.checked.${s}.values.${np})
            ) (filter (np: byName ? ${np}) (attrNames cs.checked.${s}.values))
          ) (filter (s: cs.checked ? ${s} && !(hostReached ? ${s})) (attrNames ownTree.reached));

          detail = lib.mapAttrs (np: p:
            lib.mapAttrs (h: s: resolveSlot {
              inherit cs np h s;
              ownFile = where (fileKindOf s.scope);
              layersIn = fromSets cs merged.origins.sets reached np h ++ roles.layers reached np h
                ++ fromFile 2 revU merged.origins.users.${u}.user np h
                ++ fromFile 3 revUH merged.origins.users.${u}."user@host" np h;
            }) (lib.filterAttrs (_: s: s.scope != "host") p.slots)
          ) byName;
        in {
          errors = revU.errors ++ revUH.errors ++ cutsHost ++ nodeRequirements ++ valueRequirements
            ++ slotErrors detail
            ++ missing on (np: h: where (fileKindOf byName.${np}.slots.${h}.scope)) detail
            ++ needsErrors fileU "user" on;
          warnings = dead fileUH revUH on ++ deadCuts fileU revU tree ++ deadCuts fileUH revUH tree;
          inherit detail tree reached on;
          use = revU.use ++ revUH.use;
          off = ownCuts;
          offByFile = { user = revU.off; "user@host" = revUH.off; };
          useByFile = { user = revU.use; "user@host" = revUH.use; };
          # What the user brings themselves (from their own `use`), whether or not the
          # host brings it too: who uses a set (DESIGN §6) counts them.
          ownReached = attrNames ownTree.reached;
          active = filter on (attrNames reached);
          deviations = deviationsOf detail;
          values = lib.mapAttrs (_: lib.mapAttrs (_: r: r.value)) detail;
          files = { user = fileU; "user@host" = fileUH; };
        };
      perUser = lib.mapAttrs ofUser users;
      fromAll = field: concatMap (u: perUser.${u}.${field}) (attrNames perUser);
      anyUserOn = n: lib.any (u: perUser.${u}.on n) (attrNames perUser);
    in {
      errors = loadErrors ++ validateCatalog catalog ++ conformanceReport.errors
        ++ leaks { catalog = prims; inherit host; users = hostUsers; }
        ++ frame ++ cs.errors ++ revHost.errors
        ++ slotErrors hostDetail
        ++ missing (np: hostOn np || anyUserOn np) (_: _: hostFile) hostDetail
        ++ needsErrors hostFile "host" hostOn
        ++ self.legacyErrors { inherit prims host hostFile hostOn hostReached perUser; }
        ++ fromAll "errors" ++ roles.errors;
      warnings = conformanceReport.warnings ++ dead hostFile revHost (n: hostOn n || anyUserOn n)
        ++ deadCuts hostFile revHost { cutHits = hostTree.cutHits ++ concatMap (u: perUser.${u}.tree.cutHits) (attrNames perUser); }
        ++ fromAll "warnings" ++ roles.warnings;
      host = hostValues;
      users = lib.mapAttrs (_: x: x.values) perUser;
      on = filter hostOn (attrNames hostReached);
      usersOn = lib.mapAttrs (_: x: x.active) perUser;
      detail = {
        host = hostDetail;
        tree = hostTree;
        use = revHost.use;
        off = revHost.off;
        deviations = deviationsOf hostDetail;
        users = perUser;
        sets = cs.checked;
        roles = { inherit (roles) held holders; };
        # What the host's spec takes as written, both sources (the graph's `take`).
        take = roleTakes hostData;
        inherit kindOfNode;
        sources = merged.origins;
      };
    };

  # resolve: like diagnose, but stops the evaluation with every error at once.
  resolve = args:
    let d = diagnose args; in
    if d.errors == [ ] then d
    else throw (M "compiler.does_not_compile" { host = args.host; n = length d.errors; } + "\n\n"
      + lib.concatMapStringsSep "\n\n" format d.errors);
}
