# Roles between machines inside a set (SPEC §2.7, DESIGN §13).
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
#
# A set declares roles (`[roles.<role>]`), each with a part: what the hosts that take
# the role get on top of the set's common part (`use` and slot values). A host takes a
# role with `[take] <set> = "<role>"`. A slot can read its value from the hosts that
# hold a role of the same set (`[from.<primitive>] <slot> = { role = "…"; slot? }`):
# their name, or one of their host-scope slots. Moving a role is one line.
#
# Soundness: values are read from the other host's *spec* (its own diagnose), never
# from its NixOS configuration. A slot that a `from` writes may not be read by another
# `from` (role_chain), so a read never needs another read and there is no recursion.
#
# The role part is the node `<set>/<role>`, below its set: it is reached only for a host
# that takes the role, cuts work on it like on any node (cutting the set or the part
# drops the role), and it is nearer than its set (its values beat the common part).
{ lib, self, root, ... }:
let
  inherit (builtins) attrNames concatMap elem filter head isAttrs isBool isString length;
  inherit (self) M fileOf setFile err warn names isNameList nameList checkFile diagnose load
    rolePart roleHostsData roleHostsWith roleTakes roleSpec roleSets roleView roleHolders
    specTree mergeSources nixSpec specSets nixPath posIn;
  sorted = lib.sort (a: b: a < b);
in
{
  # The node of a role's part.
  rolePart = s: r: "${s}/${r}";

  # Every host with a host file under `root` or an entry in the Nix spec `sp` (SPEC
  # §2.6), by name: its spec with both sources merged (what `diagnose` reads for it).
  # A host that exists only in Nix holds roles like any other.
  roleHostsWith = sp:
    let
      dir = dirOf (dirOf (fileOf { host = "x"; } "host"));
      full = root + "/${dir}";
      onDisk = if builtins.pathExists full
        then attrNames (lib.filterAttrs (h: t: t == "directory" && builtins.pathExists (root + "/${fileOf { host = h; } "host"}")) (builtins.readDir full))
        else [ ];
      inNix = attrNames (specTree sp).hosts;
    in
    lib.genAttrs (lib.unique (onDisk ++ inNix)) (h: (mergeSources ((load h) // { spec = sp; })).hostData);
  roleHostsData = roleHostsWith nixSpec;

  # A host's `take`, read leniently (checked in roleView): { <set> = [ <role> … ]; }.
  roleTakes = hostData:
    let t = hostData.take or { }; in
    if !(isAttrs t) then { } else
    lib.mapAttrs (_: v: if isString v then [ v ] else nameList v) t;

  # The roles of every set, checked once: { sets.<s> = { roles.<r> = { many; description;
  # use; values; }; }; entries = [ from … ]; errors; }.
  roleSpec = { byName, nodes, contains, setData }:
    let
      partNodes = lib.listToAttrs (concatMap (s:
        let rs = setData.${s}.roles or { }; in
        lib.optionals (isAttrs rs) (map (r: lib.nameValuePair (rolePart s r) { node = "set"; role = r; set = s; use = [ ]; off = [ ]; }) (attrNames rs))
      ) (attrNames setData));
      allNodes = nodes // partNodes;
      partKeys = [ "description" "many" "use" "from" ];

      # A `from` table: [from.<primitive>] <slot> = { role = "<role>"; slot = "<p>.<s>"; }.
      fromIn = { file, s, part, data, declared, values }:
        let
          e = code: err code file;
          where = if part == null then "from" else "roles.${part}.from";
          ofPrimitive = np: t:
            if !(byName ? ${np}) then [ { error = e "unknown" (M "compiler.unknown_primitive" { inherit file; name = np; known = names (attrNames byName); }); } ]
            else if !(isAttrs t) then [ { error = e "shape" (M "compiler.not_a_table" { inherit file; name = "${where}.${np}"; }); } ]
            else lib.mapAttrsToList (h: ref:
              let
                sl = byName.${np}.slots.${h} or null;
                target = "${np}.${h}";
                srcRef = ref.slot or null;
                parts = if isString srcRef then lib.splitString "." srcRef else [ ];
                sp = if length parts == 2 then head parts else null;
                sh = if length parts == 2 then lib.last parts else null;
                src = if sp != null then byName.${sp}.slots.${sh} or null else null;
                well = isAttrs ref && isString (ref.role or null) && (srcRef == null || isString srcRef)
                  && lib.all (k: elem k [ "role" "slot" ]) (attrNames ref);
              in
              if sl == null then { error = e "unknown" (M "compiler.unknown_slot" { inherit file; primitive = np; slot = h; known = names (attrNames byName.${np}.slots); }); }
              else if !well then { error = e "shape" (M "compiler.role.bad_from" { inherit file; ref = target; key = where; }); }
              else if !(elem ref.role declared) then { error = e "unknown" (M "compiler.role.unknown_role" { inherit file; ref = target; set = s; role = ref.role; known = names declared; }); }
              else if srcRef != null && src == null then { error = e "unknown" (M "compiler.role.bad_source" { inherit file; ref = target; slot = srcRef; }); }
              else if src != null && src.scope != "host" then { error = e "scope" (M "compiler.role.source_scope" { inherit file; ref = target; slot = srcRef; scope = src.scope; }); }
              else if (values.${np} or { }) ? ${h} then { error = e "shape" (M "compiler.role.value_and_from" { inherit file; ref = target; }); }
              else { entry = {
                set = s; inherit part np h file;
                node = if part == null then s else rolePart s part;
                role = ref.role;
                slot = if srcRef == null then null else { np = sp; h = sh; ref = srcRef; };
              }; }
            ) t;
          checked = if !(isAttrs data) then [ { error = e "shape" (M "compiler.not_a_table" { inherit file; name = where; }); } ]
            else concatMap (np: ofPrimitive np data.${np}) (attrNames data);
        in checked;

      ofSet = s: data:
        let
          file = setFile s;
          e = code: err code file;
          rs = data.roles or { };
          declared = if isAttrs rs then attrNames rs else [ ];
          ofRole = r: part:
            let
              ok = isAttrs part;
              d = if ok then part else { };
              checked = checkFile { kind = "set"; inherit file; data = removeAttrs d [ "many" "description" "from" ]; byName = byName; nodes = allNodes; where = fileOf { }; };
              # A part that uses its own set (directly or through others) is a cycle.
              reachesOwn = lib.any (u: u == s || elem s (contains.${u} or [ ])) checked.use;
              bad = filter (k: elem k [ "off" "roles" "take" "users" ]) (attrNames d);
            in {
              many = (d.many or false) == true;
              description = if isString (d.description or null) then d.description else "";
              use = filter (n: !(partNodes ? ${n})) checked.use;
              inherit (checked) values;
              errors =
                lib.optional (lib.hasInfix "/" r) (e "shape" (M "compiler.role.slash" { inherit file; role = r; }))
                ++ lib.optional (!ok) (e "shape" (M "compiler.not_a_table" { inherit file; name = "roles.${r}"; }))
                ++ lib.optional (ok && d ? many && !(isBool d.many)) (e "type" (M "compiler.role.many_not_bool" { inherit file; role = r; }))
                ++ lib.optional (ok && d ? description && !(isString d.description)) (e "type" (M "compiler.description_not_text" { inherit file; key = "roles.${r}.description"; }))
                ++ map (k: e "shape" (M "compiler.role.part_key" { inherit file; role = r; key = k; })) bad
                ++ lib.optionals ok checked.errors
                ++ lib.optional (ok && reachesOwn) (e "cycle" (M "compiler.role.cycle" { inherit file; role = r; set = s; }));
              from = if ok && d ? from then fromIn { inherit file s declared; part = r; data = d.from; values = checked.values; } else [ ];
            };
          roles = if isAttrs rs then lib.mapAttrs ofRole rs else { };
          common = if data ? from then fromIn { inherit file s declared; part = null; data = data.from; values = data; } else [ ];
          used = nameList (data.use or null) ++ concatMap (r: nameList (if isAttrs rs.${r} then rs.${r}.use or null else null)) declared;
          useParts = map (n: e "shape" (M "compiler.role.use_part" { inherit file; name = n; set = allNodes.${n}.set; role = allNodes.${n}.role; }))
            (filter (n: partNodes ? ${n}) used);
        in {
          inherit roles;
          from = common ++ concatMap (r: roles.${r}.from) declared;
          errors = lib.optional (!(isAttrs rs)) (e "shape" (M "compiler.not_a_table" { inherit file; name = "roles"; }))
            ++ concatMap (r: roles.${r}.errors) declared ++ lib.unique useParts;
        };
      perSet = lib.mapAttrs ofSet setData;
      found = concatMap (s: perSet.${s}.from) (attrNames setData);
      raw = filter (x: x ? entry) found;
      targets = lib.unique (map (x: "${x.entry.np}.${x.entry.h}") raw);
      # A slot written by a `from` cannot be read by another: no chains, so no recursion.
      chained = x: x.entry.slot != null && elem x.entry.slot.ref targets;
    in {
      sets = lib.mapAttrs (_: x: { inherit (x) roles; }) (lib.filterAttrs (s: _: (setData.${s} ? roles)) perSet);
      nodes = partNodes;
      entries = map (x: x.entry) (filter (x: !(chained x)) raw);
      errors = concatMap (s: perSet.${s}.errors) (attrNames setData)
        ++ map (x: x.error) (filter (x: x ? error) found)
        ++ map (x: err "role_chain" x.entry.file (M "compiler.role.chain" { file = x.entry.file; ref = "${x.entry.np}.${x.entry.h}"; slot = x.entry.slot.ref; })) (filter chained raw);
    };

  # The set check with roles: role parts become nodes (a host that takes a role finds
  # its part below the set), and "contains" learns that a part is nearer than its set
  # (a set that contains the set contains its parts too).
  roleSets = { byName, setData, hostData }: cs:
    let
      spec = roleSpec { inherit byName setData; inherit (cs) nodes contains; };
      takes = roleTakes hostData;
      declared = s: attrNames (spec.sets.${s}.roles or { });
      taken = s: filter (r: elem r (declared s)) (takes.${s} or [ ]);
      parts = lib.mapAttrs (n: x: x // { use = spec.sets.${x.set}.roles.${x.role}.use; }) spec.nodes;
      extended = lib.mapAttrs (s: x: x // { use = x.use ++ map (rolePart s) (taken s); })
        (lib.filterAttrs (s: _: takes ? ${s} && (cs.nodes.${s}.node or "") == "set") cs.nodes);
      # Containment between sets and parts, for "a set beats the sets it contains".
      next = n:
        let x = parts.${n} or null; in
        if x != null then [ x.set ] ++ filter (u: cs.checked ? ${u}) x.use ++ concatMap (u: map (rolePart u) (declared u)) (filter (u: cs.checked ? ${u}) x.use)
        else if cs.checked ? ${n} then
          let us = filter (u: cs.checked ? ${u}) cs.checked.${n}.use; in us ++ concatMap (u: map (rolePart u) (declared u)) us
        else [ ];
      go = seen: n: if elem n seen then seen else lib.foldl' go (seen ++ [ n ]) (next n);
      all = attrNames cs.checked ++ attrNames parts;
    in
    cs // {
      nodes = cs.nodes // parts // extended;
      contains = lib.genAttrs all (n: lib.remove n (go [ ] n));
      roles = spec;
      errors = cs.errors ++ spec.errors;
    };

  # What roles mean for one host: the layers they give a slot (`layers reached np h`),
  # the roles it holds, its errors and warnings. `others` = { <host> = hostData; } with
  # this host's own.
  roleView = { catalog, host, hostData, byName, cs, sets, others, hostTree, isOn, perUser, hostFile, origins ? { } }:
    let
      # Where a part of a set is written when it comes from the Nix spec only (nixspec.nix):
      # `{ attr; path; line; }` to add to a layer's source, else `{ }`.
      nixAt = s: keys:
        let
          o = origins.${s} or null;
          inNix = o != null && o.nix != null && lib.hasAttrByPath keys o.nix;
          inToml = o != null && lib.hasAttrByPath keys (o.toml or { });
          p = posIn (lib.attrByPath (lib.init keys) null (if o != null then o.raw else null)) (lib.last keys);
          at = if p != null then p else o.pos;
        in
        lib.optionalAttrs (inNix && !inToml) {
          attr = lib.concatStringsSep "." ([ "sets" s ] ++ keys);
          path = if at != null then at.path else nixPath;
          line = if at != null then at.line else null;
        };
      spec = cs.roles;
      takes = roleTakes hostData;
      rawTake = hostData.take or { };
      takeErrors =
        if !(hostData ? take) then [ ]
        else if !(isAttrs rawTake) then [ (err "type" hostFile (M "compiler.role.take_not_table" { file = hostFile; })) ]
        else concatMap (s:
          let v = rawTake.${s}; rs = attrNames (spec.sets.${s}.roles or { }); in
          if !(isString v || isNameList v) then [ (err "type" hostFile (M "compiler.role.take_not_names" { file = hostFile; set = s; })) ]
          else if !(cs.checked ? ${s}) then [ (err "unknown" hostFile (M "compiler.role.take_unknown_set" { file = hostFile; set = s; known = names (attrNames spec.sets); })) ]
          else map (r: err "unknown" hostFile (M "compiler.role.unknown_role" { file = hostFile; ref = "take.${s}"; set = s; role = r; known = names rs; }))
            (filter (r: !(elem r rs)) takes.${s})
        ) (attrNames rawTake);
      valid = concatMap (s: map (r: { set = s; role = r; }) (filter (r: spec.sets ? ${s} && spec.sets.${s}.roles ? ${r}) takes.${s})) (attrNames takes);
      held = filter (x: hostTree.reached ? ${rolePart x.set x.role}) valid;
      deadTakes = map (x: warn hostFile (M "compiler.role.dead_take" { file = hostFile; set = x.set; role = x.role; }))
        (filter (x: !(elem x held)) valid);
      useParts = map (n: err "shape" hostFile (M "compiler.role.use_part" { file = hostFile; name = n; set = spec.nodes.${n}.set; role = spec.nodes.${n}.role; }))
        (filter (n: spec.nodes ? ${n}) (nameList (hostData.use or null)));
      userUseParts = concatMap (u:
        let x = perUser.${u}; in
        map (n: err "shape" x.files.user (M "compiler.role.use_part" { file = x.files.user; name = n; set = spec.nodes.${n}.set; role = spec.nodes.${n}.role; }))
          (filter (n: spec.nodes ? ${n}) x.use)
      ) (attrNames perUser);

      # The others' spec, each diagnosed on its own (only what is asked is evaluated).
      # Their own users do not change what a host holds or its host-scope values.
      otherSpec = lib.mapAttrs (x: d: diagnose { inherit catalog sets others; host = x; hostData = d; users = { }; }) others;
      heldBy = x: if x == host then held else otherSpec.${x}.detail.roles.held;
      holdersOf = s: r: sorted (filter (x: elem { set = s; role = r; } (heldBy x)) (attrNames others));
      holders = lib.mapAttrs (s: v: lib.mapAttrs (r: _: holdersOf s r) v.roles) spec.sets;
      slotOf = x: sl: otherSpec.${x}.detail.host.${sl.np}.${sl.h};

      read = e:
        let
          role = spec.sets.${e.set}.roles.${e.role};
          hs = holders.${e.set}.${e.role};
          got = if e.slot == null then map (x: { defined = true; value = x; }) hs else map (x: slotOf x e.slot) hs;
          vals = map (g: g.value) (filter (g: g.defined) got);
          value = if role.many then vals else head vals;
          sl = byName.${e.np}.slots.${e.h};
        in
        if !role.many && hs == [ ] then { status = "missing"; inherit hs; }
        else if !role.many && length hs > 1 then { status = "ambiguous"; inherit hs; }
        else if !role.many && vals == [ ] then { status = "undefined"; inherit hs; }
        else if !(sl.type.check value) then { status = "type"; inherit hs value; type = sl.type.description; }
        else { status = "ok"; inherit hs value; };

      layers = reached: np: h:
        let
          partValues = concatMap (n:
            let x = spec.nodes.${n}; vals = spec.sets.${x.set}.roles.${x.role}.values.${np} or { }; in
            lib.optional (vals ? ${h}) {
              level = 1; value = vals.${h}; set = n;
              source = { kind = "set"; set = x.set; role = x.role; via = reached.${n}.via; attached_in = reached.${n}.file; path = setFile x.set; }
                // nixAt x.set [ "roles" x.role np h ];
            }
          ) (filter (n: spec.nodes ? ${n}) (attrNames reached));
          reads = concatMap (e:
            let r = read e; in
            lib.optional (r.status == "ok") {
              level = 1; inherit (r) value; set = e.node;
              source = { kind = "role"; set = e.set; role = e.role; hosts = r.hs; slot = if e.slot == null then null else e.slot.ref;
                         via = reached.${e.node}.via; attached_in = reached.${e.node}.file; path = e.file; }
                // nixAt e.set ((if e.part == null then [ ] else [ "roles" e.part ]) ++ [ "from" e.np e.h ]);
            }
          ) (filter (e: e.np == np && e.h == h && reached ? ${e.node}) spec.entries);
        in partValues ++ reads;

      readErrors = reached: isOn: keep: map (e:
        let r = read e; ref = "${e.np}.${e.h}"; in
        if r.status == "missing" then err "role_missing" e.file (M "compiler.role.missing" { file = e.file; inherit ref host; set = e.set; role = e.role; })
        else if r.status == "ambiguous" then err "role_ambiguous" e.file (M "compiler.role.ambiguous" { file = e.file; inherit ref; set = e.set; role = e.role; hosts = names r.hs; })
        else err "type" e.file (M "compiler.role.wrong_type" { file = e.file; inherit ref; set = e.set; role = e.role; type = r.type; value = builtins.toJSON r.value; })
      ) (filter (e: reached ? ${e.node} && isOn e.np && keep byName.${e.np}.slots.${e.h}.scope && elem (read e).status [ "missing" "ambiguous" "type" ]) spec.entries);

      ambiguousHeld = concatMap (x:
        let hs = holders.${x.set}.${x.role}; in
        lib.optional (!spec.sets.${x.set}.roles.${x.role}.many && length hs > 1)
          (err "role_ambiguous" hostFile (M "compiler.role.ambiguous_holder" { file = hostFile; set = x.set; role = x.role; hosts = names hs; }))
      ) held;
    in {
      inherit layers held holders;
      errors = takeErrors ++ useParts ++ lib.unique userUseParts ++ ambiguousHeld
        ++ lib.unique (readErrors hostTree.reached isOn (sc: sc == "host")
          ++ concatMap (u: readErrors perUser.${u}.reached perUser.${u}.on (sc: sc != "host")) (attrNames perUser));
      warnings = deadTakes;
    };

  # Who holds each role, over every host (TOML or Nix): { <set>.<role> = [ <host> … ]; }.
  roleHolders = catalog:
    let
      others = roleHostsData;
      held = lib.mapAttrs (h: d: (diagnose { inherit catalog others; host = h; hostData = d; users = { }; sets = specSets.sets; }).detail.roles.held) others;
      declared = lib.filterAttrs (_: d: isAttrs (d.roles or null)) specSets.sets;
    in
    lib.mapAttrs (s: d: lib.mapAttrs (r: _: sorted (filter (h: elem { set = s; role = r; } held.${h}) (attrNames others))) d.roles) declared;
}
