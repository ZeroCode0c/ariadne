# The graph document (SPEC §1.2) the CLI reads.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, namespace, conformance, ... }:
let
  inherit (builtins) attrNames attrValues concatMap elem filter;
  inherit (self) files M fileKinds fileOf setFile format catalog conformanceReport checkSets
    nodesOf diagnose setData load toContract graph isLegacy legacyEntry
    specSets specFilesOf nixDoc nixSpec
    disconnectedRecorded pendingFileName
    roleSpec roleHolders;
in
{
  # The graph (SPEC §1.2): what the CLI reads. Keys and codes in English; names,
  # paths and messages are the flake's.
  toContract = {
    error = e: { inherit (e) code file; message = format e; };
    warning = w: { inherit (w) file message; };
    slot = r: { inherit (r) value defined layers; };
    values = lib.mapAttrs (_: lib.mapAttrs (_: toContract.slot));
    tree = kindOfNode: on: t: map (n: { name = n; kind = kindOfNode n; inherit (t.reached.${n}) via file; on = on n; }) (attrNames t.reached);
    cuts = t: map (c: { node = c.name; inherit (c) via file by; }) t.cutHits;
    sets = kindOfNode: t: map (n: { name = n; via = t.reached.${n}.via; attached_in = t.reached.${n}.file; })
      (filter (n: kindOfNode n == "set") (attrNames t.reached));
  };

  graph = hosts:
    let
      prims = filter (p: p ? name) catalog;
      byName = lib.listToAttrs (map (p: lib.nameValuePair p.name p) prims);
      diagnosed = lib.genAttrs hosts (h: diagnose (load h));
      perHost = lib.mapAttrs (h: d:
        let k = d.detail.kindOfNode; src = d.detail.sources; in {
          ok = d.errors == [ ];
          errors = map toContract.error d.errors;
          warnings = map toContract.warning d.warnings;
          file = fileOf { host = h; } "host";
          spec_files = specFilesOf src.host;
          users = attrNames d.users;
          use = d.detail.use;
          off = d.detail.off;
          active = d.on;
          tree = toContract.tree k (n: elem n d.on) d.detail.tree;
          cuts = toContract.cuts d.detail.tree;
          deviations = d.detail.deviations;
          sets = toContract.sets k d.detail.tree;
          values = toContract.values d.detail.host;
          roles = d.detail.roles.held;
          take = d.detail.take;
          user_values = lib.mapAttrs (u: x: {
            inherit (x) files use off active deviations;
            spec_files = lib.mapAttrs (_: specFilesOf) src.users.${u};
            off_by_file = x.offByFile;
            use_by_file = x.useByFile;
            own_sets = filter (n: k n == "set") x.ownReached;
            tree = toContract.tree k x.on x.tree;
            cuts = toContract.cuts x.tree;
            sets = toContract.sets k x.tree;
            values = toContract.values x.detail;
          }) d.detail.users;
        }) diagnosed;

      # The sets of both sources (TOML and Nix, nixspec.nix), merged.
      allSets = specSets.sets;
      cs = checkSets { inherit byName; setData = allSets; nodes = nodesOf catalog // lib.mapAttrs (_: _: { node = "set"; use = [ ]; off = [ ]; }) allSets; };
      # Roles (SPEC §2.7): each set's roles and what its slots read from them.
      rs = roleSpec { inherit byName; setData = allSets; inherit (cs) nodes contains; };
      fromOf = s: part: lib.foldl' lib.recursiveUpdate { } (map (e: { ${e.np}.${e.h} = { inherit (e) role; slot = if e.slot == null then null else e.slot.ref; }; })
        (filter (e: e.set == s && e.part == part) rs.entries));
      # Who uses each set, and what each of them cuts below it (DESIGN §6). Only the
      # attacher's own cuts count: the set's own `off` (or a nested set's) is not theirs.
      ownCutsUnder = s: files: cuts: lib.unique (map (c: c.node) (filter (c: elem s c.via && elem c.by files) cuts));
      attachers = s: concatMap (h:
        let hv = perHost.${h}; in
        lib.optional (lib.any (x: x.name == s) hv.sets) { host = h; user = null; cuts = ownCutsUnder s [ hv.file ] hv.cuts; }
        ++ concatMap (u:
          let uv = hv.user_values.${u}; in
          lib.optional (elem s uv.own_sets)
            { host = h; user = u; cuts = ownCutsUnder s ([ hv.file ] ++ attrValues uv.files) uv.cuts; }
        ) hv.users
      ) hosts;
      usage = lib.mapAttrs (s: _: attachers s) cs.checked;
      cutByAll = s: let a = usage.${s}; in
        # A node the set already cuts itself has nothing left to drop.
        if a == [ ] then [ ] else filter (n: lib.all (x: elem n x.cuts) a && !(elem n cs.checked.${s}.off))
          (lib.unique (concatMap (x: x.cuts) a));
      specFileList = lib.attrValues (lib.mapAttrs (_: x: x.spec_files) perHost)
        ++ concatMap (h: concatMap attrValues (map (x: x.spec_files) (attrValues perHost.${h}.user_values))) hosts
        ++ map (s: specFilesOf specSets.origins.${s}) (attrNames specSets.origins);
      # Disconnected nodes (DESIGN §18): in the catalog, in use on no host and by no user.
      # Disconnecting is not deleting, so this is expected — but a decision and an oversight
      # look identical unless the decision is written down in [disconnected].
      activeAnywhere = lib.unique (concatMap (h:
        let hv = perHost.${h}; in
        hv.active ++ concatMap (u: hv.user_values.${u}.active) hv.users) hosts);
      declaredOf = n: disconnectedRecorded.${n} or null;
      disconnectedNames = filter (n: !(elem n activeAnywhere)) (attrNames byName);
      disconnected = map (n:
        let d = declaredOf n; in {
          name = n;
          inherit (byName.${n}) kind;
          declared = d != null;
          since = if d == null then null else toString (d.since or "");
          why = if d == null then null else toString (d.why or "");
        }) disconnectedNames;
      # A note that lies is worse than no note: one on a node that is in use, or on a name
      # the catalog does not have, is the way these rot.
      staleDisconnected = filter (n: elem n activeAnywhere) (attrNames disconnectedRecorded);
      unknownDisconnected = filter (n: !(byName ? ${n})) (attrNames disconnectedRecorded);
      suggestions =
        concatMap (s: map (n: { code = "drop_member"; set = s; node = n; message = M "compiler.suggest_drop" { set = s; node = n; file = setFile s; }; }) (cutByAll s)) (attrNames cs.checked)
        ++ map (s: { code = "unused_set"; set = s; message = M "compiler.suggest_unused" { set = s; file = setFile s; }; })
          (filter (s: usage.${s} == [ ] && !(lib.any (o: elem s cs.checked.${o}.use) (attrNames cs.checked))) (attrNames cs.checked))
        ++ map (n: { code = "unused_node"; node = n;
                     message = M "compiler.suggest_disconnected" { node = n; pending = toString pendingFileName; }; })
          (filter (n: declaredOf n == null) disconnectedNames)
        ++ map (n: { code = "stale_disconnected"; node = n;
                     message = M "compiler.suggest_stale_disconnected" { node = n; pending = toString pendingFileName; }; })
          staleDisconnected
        ++ map (n: { code = "unknown_disconnected"; node = n;
                     message = M "compiler.suggest_unknown_disconnected" { node = n; pending = toString pendingFileName; }; })
          unknownDisconnected;
    in {
      # 2: wave 1 (legacy nodes, the Nix spec, roles). docs/graph.schema.json describes it.
      schema = 2;
      generator = "ariadne compiler";
      inherit namespace files suggestions disconnected;
      # Where the spec comes from (SPEC §2.6): the sources in use, and what the Nix one
      # gives each file (by its TOML path), so the CLI refuses to edit it in TOML.
      sources = lib.optional (lib.any (x: x.toml != null) specFileList) "toml" ++ lib.optional (nixSpec != null) "nix";
      nix_spec = lib.foldl' (a: o: a // nixDoc o) { } (lib.attrValues specSets.origins
        ++ concatMap (h: let src = diagnosed.${h}.detail.sources; in [ src.host ] ++ concatMap attrValues (attrValues src.users)) hosts);
      conformance = conformanceReport.summary;
      frame_keys = lib.mapAttrs (_: fk: fk.frame) fileKinds;
      accepts = lib.mapAttrs (_: fk: fk.accepts) fileKinds;
      catalog = map (p: {
        inherit (p) name kind path needs level;
        description = p.description or "";
        halves = lib.optional (p ? nixos) "system" ++ lib.optional (p ? home) "user";
        owns = map (o: {
          name = o.id; inherit (o) kind level; into = o.into or null; description = o.description or "";
          halves = lib.optional (o ? nixos) "system" ++ lib.optional (o ? home) "user";
        }) (attrValues p.owns);
        slots = lib.mapAttrs (_: s: {
          inherit (s) scope merge;
          type = s.type.description or "?";
          required = !(s ? default);
          description = s.description or "";
        } // lib.optionalAttrs (s ? default) { inherit (s) default; }) p.slots;
      } // lib.optionalAttrs (isLegacy p) { legacy = legacyEntry p; }) prims;
      sets = lib.mapAttrs (s: r: {
        path = setFile s;
        description = allSets.${s}.description or "";
        spec_files = specFilesOf specSets.origins.${s};
        inherit (r) use off values;
        used_by = usage.${s};
        from = fromOf s null;
        roles = lib.mapAttrs (r: x: { inherit (x) many description use values; from = fromOf s r; }) (rs.sets.${s}.roles or { });
      }) cs.checked;
      roles = roleHolders catalog;
      hosts = perHost;
    };
}
