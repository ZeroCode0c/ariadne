# Compiler tests (SPEC §2, docs/DESIGN.es.md). Returns the names of the failing tests:
# [] is success. Run: tools/test-compiler.sh (or `nix build .#checks.<system>.compiler`).
#
# Exhaustive where it can be: every slot of every test primitive in each kind of file
# (against a table written apart from the compiler), precedence over every subset of
# layers, and cuts at every node of a nested tree (against a reachability oracle
# written here, independently). The suite runs in every language the catalogs have.
{ lib }:
let
  inherit (lib) types;
  mkWith = extra: language: import ../. ({ inherit lib language; root = ./repo; namespace = "t"; primitives = [ ./repo/modules/engine ./repo/modules/tui ]; } // extra);
  mk = mkWith { };
  # Conformance (DESIGN §8) over repo/modules and repo/legacy, with a given pending list.
  withPending = file: mkWith { conformance = { modules = [ ./repo/modules ./repo/legacy ]; pending = file; }; } "en";
  confCodes = file: let c = withPending file; d = c.diagnose (c.load "desktop"); in { errors = map (e: e.code) d.errors; warnings = lib.length d.warnings; };
  C = mk "en";
  # The fixture repo with a legacy node: hosts/desktop/default.nix wraps its config.nix.
  withLegacy = extra: mkWith ({ primitives = [ ./repo/modules/engine ./repo/modules/tui ./repo/hosts/desktop ]; } // extra) "en";
  CL = withLegacy { };
  legacyConf = file: withLegacy { conformance = { modules = [ ./repo/modules ./repo/legacy ]; pending = file; }; };
  legacyCodes = file: let c = legacyConf file; d = c.diagnose (c.load "desktop"); in { errors = map (e: e.code) d.errors; warnings = lib.length d.warnings; };
  dummy = ./halves/good.nix; # diagnose never imports halves: any path marks one

  # Test primitives. a, b, c and n are on per host (system half); t per user.
  a = {
    name = "a"; kind = "service"; nixos = dummy;
    slots = {
      e = { scope = "host"; type = types.int; default = 1; };
      u = { scope = "user"; type = types.int; default = 10; };
      ue = { scope = "user@host"; type = types.int; default = 100; };
    };
  };
  b = {
    name = "b"; kind = "program"; nixos = dummy;
    slots = {
      required = { scope = "user"; type = types.str; };
      ofHost = { scope = "host"; type = types.str; };
    };
  };
  c = {
    name = "c"; kind = "package"; nixos = dummy;
    slots = {
      list = { scope = "host"; type = types.listOf types.str; default = [ ]; merge = "union"; };
      mine = { scope = "user"; type = types.listOf types.str; default = [ ]; merge = "union"; };
    };
  };
  t = {
    name = "t"; kind = "program"; home = dummy;
    slots.x = { scope = "user"; type = types.int; default = 0; };
    owns.al = { kind = "fragment"; into = "shell"; home = dummy; };
  };
  n = { name = "n"; kind = "service"; nixos = dummy; needs = [ "a" ]; };
  # Both halves: the host switches the system half, each user the home half.
  w = {
    name = "w"; kind = "package"; nixos = dummy; home = dummy;
    slots.mine = { scope = "user"; type = types.listOf types.str; default = [ ]; merge = "union"; };
  };
  # Maps merged key by key (`merge = "keys"`, DESIGN §5): every layer adds its keys.
  m = {
    name = "m"; kind = "setting"; nixos = dummy; home = dummy;
    slots = {
      apps = { scope = "user"; type = types.attrsOf types.str; default = { base = "d"; }; merge = "keys"; };
      ports = { scope = "host"; type = types.attrsOf types.int; default = { web = 80; }; merge = "keys"; };
      here = { scope = "user@host"; type = types.attrsOf types.int; default = { }; merge = "keys"; };
    };
  };
  fx = [ a b c t n w m ];
  # A legacy node (DESIGN §12): an existing module, per machine (`legacyOf`).
  l = { name = "l"; kind = "legacy"; nixos = dummy; legacyOf = [ "H" ]; };
  lh = { name = "lh"; kind = "legacy"; home = dummy; legacyOf = [ "H" ]; };

  # Roles (SPEC §2.7): a server and its client, as in "watch videos together".
  srv = {
    name = "srv"; kind = "service"; nixos = dummy;
    slots = {
      port = { scope = "host"; type = types.int; default = 8999; };
      label = { scope = "host"; type = types.str; default = "box"; };
      peers = { scope = "host"; type = types.listOf types.str; default = [ ]; };
      mine = { scope = "user"; type = types.int; default = 0; };
    };
  };
  cl = {
    name = "cl"; kind = "program"; nixos = dummy;
    slots = {
      server = { scope = "host"; type = types.str; };
      port = { scope = "host"; type = types.int; };
      room = { scope = "host"; type = types.str; default = "main"; };
    };
  };
  # sp: everyone gets the client, which reads the server's name and port; the server
  # role brings the server, which lists the clients (a role many hosts may take).
  spSet = {
    use = [ "cl" ];
    from.cl = { server.role = "server"; port = { role = "server"; slot = "srv.port"; }; };
    roles.server = { use = [ "srv" ]; from.srv.peers.role = "client"; };
    roles.client.many = true;
  };

  expectedAccepts = {
    host = [ "host" ];
    user = [ "user" ];
    "user@host" = [ "user" "user@host" ];
    set = [ "host" "user" "user@host" ];
  };

  suite = C:
    let
      declare = p: C.declare p;
      validate = ps: C.validateCatalog (map declare ps);
      diag = { catalog ? fx, host ? { }, user ? { }, onHost ? { }, users ? null, sets ? { }, spec ? null }:
        C.diagnose {
          catalog = map declare catalog;
          inherit sets spec;
          host = "H";
          hostData = { users = [ "u" ]; } // host;
          users = if users != null then users else { u = { data = user; dataOnHost = onHost; }; };
        };
      warnings = d: lib.length d.warnings;
      codes = d: map (e: e.code) d.errors;
      clean = d: d.errors == [ ];
      only = code: d: codes d == [ code ];
      firstMessage = d: (lib.head d.errors).message;
      on = d: lib.sort (x: y: x < y) d.on;
      userOn = d: lib.sort (x: y: x < y) d.usersOn.u;

      sample = s: s.default or ({ bool = true; int = 0; str = "x"; listOf = [ ]; }.${s.type.name});
      scopeTests = cat: lib.concatMap (p:
        lib.concatMap (h:
          lib.mapAttrsToList (kind: accepts:
            let
              s = p.slots.${h};
              spec = { ${p.name} = { ${h} = sample s; }; };
              d = diag {
                catalog = cat;
                host = lib.optionalAttrs (kind == "host") spec;
                user = lib.optionalAttrs (kind == "user") spec;
                onHost = lib.optionalAttrs (kind == "user@host") spec;
                sets = lib.optionalAttrs (kind == "set") { s = spec; };
              };
              accepted = lib.elem s.scope accepts;
              hasScope = lib.elem "scope" (codes d);
            in {
              name = "scope: ${p.name}.${h} (${s.scope}) in ${kind} -> ${if accepted then "accepted" else "refused"}";
              ok = if accepted then !hasScope else hasScope;
            }
          ) expectedAccepts
        ) (builtins.attrNames (p.slots or { }))
      ) cat;

      # --- cuts at every node of a nested tree, against an independent oracle.
      # top uses [ mid c ]; mid uses [ a leaf ]; leaf uses [ t ]; t owns t/al.
      treeSets = { top.use = [ "mid" "c" ]; mid.use = [ "a" "leaf" ]; leaf.use = [ "t" ]; };
      children = { top = [ "mid" "c" ]; mid = [ "a" "leaf" ]; leaf = [ "t" ]; t = [ "t/al" ]; };
      below = x: [ x ] ++ lib.concatMap below (children.${x} or [ ]);
      prims = [ "a" "c" "t" "t/al" ];
      cutTests = map (cut:
        let
          d = diag { host = { use = [ "top" ]; off = [ cut ]; }; sets = treeSets; };
          want = lib.sort (x: y: x < y) (lib.filter (p: !(lib.elem p (below cut))) prims);
        in {
          name = "cut ${cut} in a nested tree -> on: ${lib.concatStringsSep " " want}";
          ok = clean d && on d == want;
        }) [ "top" "mid" "leaf" "a" "c" "t" "t/al" ];

      evaluate = { half, isOn ? true, e ? 1, extra ? [ ], compiler ? C }:
        (lib.evalModules {
          specialArgs = { host = "H"; username = "u"; osConfig = { }; system = "x86_64-linux"; inputs = { tool = "from-specialArgs"; }; };
          modules = [
            (compiler.nixosModule {
              catalog = [ (declare (a // { nixos = half; })) ];
              resolved = {
                host.a = { inherit e; };
                users.u.a = { u = 10; ue = 100; };
                on = lib.optional isOn "a";
                usersOn.u = [ ];
                warnings = [ ];
              };
            })
            { options.out = lib.mkOption { type = types.str; default = "not-mounted"; }; }
            { options.warnings = lib.mkOption { type = types.listOf types.str; default = [ ]; }; }
          ] ++ extra;
        }).config.out;
      evalLegacy = isOn:
        let c = (lib.evalModules {
          specialArgs.username = "alice";
          modules = [
            (C.nixosModule {
              catalog = [ (declare { name = "l"; kind = "legacy"; nixos = ./repo/hosts/desktop/config.nix; legacyOf = [ "H" ]; }) ];
              resolved = { host = { }; users = { }; on = lib.optional isOn "l"; usersOn = { }; warnings = [ ]; };
            })
            { options.legacyOut = lib.mkOption { type = types.str; default = "not-mounted"; }; }
            { options.legacyExtra = lib.mkOption { type = types.str; default = "not-imported"; }; }
            { options.warnings = lib.mkOption { type = types.listOf types.str; default = [ ]; }; }
          ];
        }).config; in if isOn then "${c.legacyOut}|${c.legacyExtra}" else c.legacyOut;
      fails = x: !(builtins.tryEval (builtins.deepSeq x x)).success;
      gives = v: x: let r = builtins.tryEval (builtins.deepSeq x x); in r.success && r.value == v;
      H = ./halves;

      # --- roles between machines (SPEC §2.7). `hosts` = every host's host.toml.
      rdiag = { host, hosts, sets ? { sp = spSet; }, catalog ? fx ++ [ srv cl ], users ? { } }:
        C.diagnose {
          catalog = map declare catalog;
          inherit host sets users;
          hostData = hosts.${host};
          others = hosts;
        };
      three = takes: lib.genAttrs [ "x" "y" "z" ] (h: { users = [ ]; use = [ "sp" ]; } // (takes.${h} or { }));
      serverOn = h: { ${h}.take.sp = "server"; };
      rhas = code: d: lib.elem code (codes d);
      # Moving the server: a host that is not the server sees only the values read from
      # the role change; nothing else (values, nodes on, errors) moves.
      moveTests = lib.concatMap (from: map (to:
        let
          ports = { x.srv.port = 1001; y.srv.port = 1002; z.srv.port = 1003; };
          hostsWith = h: lib.mapAttrs (n: v: v // ports.${n}) (three (serverOn h));
          readers = lib.filter (r: r != from && r != to) [ "x" "y" "z" ];
          before = r: rdiag { host = r; hosts = hostsWith from; };
          after = r: rdiag { host = r; hosts = hostsWith to; };
          changed = r: lib.concatMap (np: lib.concatMap (h: lib.optional ((before r).host.${np}.${h} != (after r).host.${np}.${h}) "${np}.${h}")
            (builtins.attrNames (before r).host.${np})) (builtins.attrNames (before r).host);
        in {
          name = "roles: moving the server from ${from} to ${to} changes only what the others read from it";
          ok = lib.all (r:
            clean (before r) && clean (after r)
            && (after r).host.cl.server == to && (after r).host.cl.port == ports.${to}.srv.port
            && changed r == (if from == to then [ ] else [ "cl.port" "cl.server" ])
            && on (before r) == on (after r)
          ) readers;
        }) [ "x" "y" "z" ]) [ "x" "y" "z" ];
      roleTests = moveTests ++ [
        { name = "roles: the client reads the server's name and port";
          ok = let d = rdiag { host = "y"; hosts = three (serverOn "x"); }; in clean d && d.host.cl.server == "x" && d.host.cl.port == 8999; }
        { name = "roles: the server's own file decides the port its clients read";
          ok = (rdiag { host = "y"; hosts = three (serverOn "x" // { x = { take.sp = "server"; srv.port = 7000; }; }); }).host.cl.port == 7000; }
        { name = "roles: the server reads itself too";
          ok = let d = rdiag { host = "x"; hosts = three (serverOn "x"); }; in clean d && d.host.cl.server == "x" && lib.elem "srv" (on d); }
        { name = "roles: only the host that takes the role gets its part";
          ok = let h = three (serverOn "x"); in lib.elem "srv" (on (rdiag { host = "x"; hosts = h; })) && !(lib.elem "srv" (on (rdiag { host = "y"; hosts = h; }))); }
        { name = "roles: the part shows in the tree as kind role, below its set";
          ok = let d = rdiag { host = "x"; hosts = three (serverOn "x"); }; in d.detail.tree.reached."sp/server".via == [ "sp" "sp/server" ] && d.detail.kindOfNode "sp/server" == "role"; }
        { name = "roles: nobody takes the role someone reads: role_missing";
          ok = let d = rdiag { host = "y"; hosts = three { }; }; in rhas "role_missing" d && lib.all (c: lib.elem c [ "role_missing" "missing" ]) (codes d); }
        { name = "roles: role_missing names the set file and says how to take it";
          ok = let d = rdiag { host = "y"; hosts = three { }; }; e = lib.findFirst (e: e.code == "role_missing") null d.errors; in e.file == "sets/sp.toml" && lib.hasInfix "take" e.message; }
        { name = "roles: nobody reads the role, nobody takes it: no error";
          ok = clean (rdiag { host = "y"; hosts = three { }; sets.sp = removeAttrs spSet [ "from" ] // { cl = { server = "fixed"; port = 1; }; }; }); }
        { name = "roles: two servers for a single role: role_ambiguous, for the readers and for each server";
          ok = let h = three (serverOn "x" // serverOn "y"); in rhas "role_ambiguous" (rdiag { host = "z"; hosts = h; })
            && lib.count (e: e.code == "role_ambiguous" && e.file == "hosts/x/host.toml") (rdiag { host = "x"; hosts = h; }).errors == 1; }
        { name = "roles: a role many may take gives the list of its hosts, sorted";
          ok = let d = rdiag { host = "x"; hosts = three (serverOn "x" // { z.take.sp = "client"; y.take.sp = [ "client" ]; }); }; in clean d && d.host.srv.peers == [ "y" "z" ]; }
        { name = "roles: a role many may take, taken by nobody, gives an empty list";
          ok = let d = rdiag { host = "x"; hosts = three (serverOn "x"); }; in clean d && d.host.srv.peers == [ ]; }
        { name = "roles: one host takes two roles of a set";
          ok = let d = rdiag { host = "x"; hosts = three { x.take.sp = [ "server" "client" ]; }; }; in clean d && d.host.srv.peers == [ "x" ]; }
        { name = "roles: the layer source says set, role, hosts and slot";
          ok = let
            d = rdiag { host = "y"; hosts = three (serverOn "x"); };
            w = lib.findFirst (x: x.wins) null d.detail.host.cl.port.layers;
          in w.level == 1 && w.source == { kind = "role"; set = "sp"; role = "server"; hosts = [ "x" ]; slot = "srv.port"; via = [ "sp" ]; attached_in = "hosts/y/host.toml"; path = "sets/sp.toml"; }; }
        { name = "roles: the own file still decides, as a deviation";
          ok = let d = rdiag { host = "x"; hosts = three (serverOn "x" // { x = { take.sp = "server"; cl.server = "localhost"; }; }); }; in
            clean d && d.host.cl.server == "localhost" && lib.any (v: v.ref == "cl.server" && v.set_value == "x") d.detail.deviations; }
        { name = "roles: a part's values beat its set's common part, without a conflict";
          ok = let
            sets.sp = spSet // { srv.label = "common"; roles = spSet.roles // { server = spSet.roles.server // { srv.label = "server"; }; }; };
            h = three (serverOn "x");
          in clean (rdiag { host = "x"; hosts = h; inherit sets; }) && (rdiag { host = "x"; hosts = h; inherit sets; }).host.srv.label == "server"; }
        { name = "roles: a set containing the set beats its part";
          ok = let
            sets = { sp = spSet // { roles = spSet.roles // { server = spSet.roles.server // { srv.label = "part"; }; }; }; top = { use = [ "sp" ]; srv.label = "top"; }; };
            h = lib.mapAttrs (_: v: v // { use = [ "top" ]; }) (three (serverOn "x"));
            d = rdiag { host = "x"; hosts = h; inherit sets; };
          in clean d && d.host.srv.label == "top"; }
        { name = "roles: a host that cuts the role's part does not hold it (and its take warns)";
          ok = let h = three { x = { take.sp = "server"; off = [ "sp/server" ]; }; }; in
            rhas "role_missing" (rdiag { host = "y"; hosts = h; }) && warnings (rdiag { host = "x"; hosts = h; }) == 1; }
        { name = "roles: a host that cuts the set does not hold its roles";
          ok = rhas "role_missing" (rdiag { host = "y"; hosts = three { x = { take.sp = "server"; off = [ "sp" ]; }; }; }); }
        { name = "roles: cutting a member of the part keeps the role, the members are what is cut";
          ok = let h = three { x = { take.sp = "server"; off = [ "srv" ]; }; }; in
            clean (rdiag { host = "y"; hosts = h; }) && (rdiag { host = "y"; hosts = h; }).host.cl.server == "x" && !(lib.elem "srv" (on (rdiag { host = "x"; hosts = h; }))); }
        { name = "roles: a user-scope slot can read a role too";
          ok = let
            sets.sp = spSet // { use = [ "cl" "t" ]; from = spSet.from // { t.x = { role = "server"; slot = "srv.port"; }; }; };
            d = rdiag { host = "y"; hosts = three (serverOn "x") // { y = { users = [ "u" ]; use = [ "sp" ]; }; }; inherit sets; users.u = { data = { }; dataOnHost = { }; }; };
          in clean d && d.users.u.t.x == 8999; }
        { name = "roles: hosts reading each other's roles in two sets: no recursion";
          ok = let
            sets = { sp = spSet; sq = spSet; };
            h = { x = { users = [ ]; use = [ "sp" "sq" ]; take.sp = "server"; }; y = { users = [ ]; use = [ "sp" "sq" ]; take.sq = "server"; }; };
            d = rdiag { host = "x"; hosts = h; inherit sets; };
          # x reads the name from both sets (they disagree: x and y); the ports agree.
          in !(fails d.errors) && codes d == [ "conflict" ] && d.host.cl.port == 8999; }
        { name = "roles: a slot a from writes cannot be read by another from: role_chain, no recursion";
          ok = let
            sets.sp = spSet // { from.cl = spSet.from.cl // { port = { role = "server"; slot = "cl.server"; }; }; };
            d = rdiag { host = "y"; hosts = three (serverOn "x"); inherit sets; };
          in !(fails d.errors) && rhas "role_chain" d; }
        { name = "roles: from a role the set does not declare"; ok = rhas "unknown" (rdiag { host = "y"; hosts = three (serverOn "x"); sets.sp = spSet // { from.cl.room.role = "nobody"; }; }); }
        { name = "roles: from a user-scope slot"; ok = rhas "scope" (rdiag { host = "y"; hosts = three (serverOn "x"); sets.sp = spSet // { from.cl.room = { role = "server"; slot = "srv.mine"; }; }; }); }
        { name = "roles: from a slot that does not exist"; ok = rhas "unknown" (rdiag { host = "y"; hosts = three (serverOn "x"); sets.sp = spSet // { from.cl.room = { role = "server"; slot = "srv.nope"; }; }; }); }
        { name = "roles: a from that is not { role, slot? }"; ok = rhas "shape" (rdiag { host = "y"; hosts = three (serverOn "x"); sets.sp = spSet // { from.cl.room = "server"; }; }); }
        { name = "roles: a value and a from for one slot in one part"; ok = rhas "shape" (rdiag { host = "y"; hosts = three (serverOn "x"); sets.sp = spSet // { cl.server = "here"; }; }); }
        { name = "roles: a value read of another type"; ok = rhas "type" (rdiag { host = "y"; hosts = three (serverOn "x"); sets.sp = spSet // { from.cl = spSet.from.cl // { port = { role = "server"; slot = "srv.label"; }; }; }; }); }
        { name = "roles: take of a role the set does not declare"; ok = rhas "unknown" (rdiag { host = "x"; hosts = three { x.take.sp = "boss"; }; }); }
        { name = "roles: take of a set that does not exist"; ok = rhas "unknown" (rdiag { host = "x"; hosts = three (serverOn "x" // { x.take = { sp = "server"; zz = "server"; }; }); }); }
        { name = "roles: take that is not a table"; ok = rhas "type" (rdiag { host = "x"; hosts = three { x.take = "server"; }; }); }
        { name = "roles: take of a set the host does not use warns"; ok = let d = rdiag { host = "x"; hosts = three (serverOn "x") // { x = { users = [ ]; take.sp = "server"; }; }; }; in warnings d == 1; }
        { name = "roles: a part is reached with take, not with use"; ok = rhas "shape" (rdiag { host = "x"; hosts = three (serverOn "x" // { x = { take.sp = "server"; use = [ "sp" "sp/server" ]; }; }); }); }
        { name = "roles: a part cannot cut (only the set or a host can)"; ok = rhas "shape" (rdiag { host = "x"; hosts = three (serverOn "x"); sets.sp = spSet // { roles = spSet.roles // { client = { many = true; off = [ "cl" ]; }; }; }; }); }
        { name = "roles: many must be true or false"; ok = rhas "type" (rdiag { host = "x"; hosts = three (serverOn "x"); sets.sp = spSet // { roles = spSet.roles // { client.many = "yes"; }; }; }); }
        { name = "roles: a part using its own set is a cycle"; ok = rhas "cycle" (rdiag { host = "x"; hosts = three (serverOn "x"); sets.sp = spSet // { roles = spSet.roles // { client.use = [ "sp" ]; }; }; }); }
        { name = "roles: a user file cannot take"; ok = rhas "unknown" (rdiag { host = "y"; hosts = three (serverOn "x") // { y = { users = [ "u" ]; use = [ "sp" ]; }; }; users.u = { data.take.sp = "server"; dataOnHost = { }; }; }); }
        { name = "roles: take, roles and from are reserved names"; ok = lib.length (validate [ (a // { name = "take"; }) ]) == 1 && lib.length (validate [ (a // { name = "from"; }) ]) == 1; }
      ];

      tests = scopeTests fx ++ scopeTests C.catalog ++ cutTests ++ roleTests ++ [
        # --- on is reachable (DESIGN §4.1)
        { name = "nothing used: nothing on"; ok = on (diag { }) == [ ]; }
        { name = "a primitive used directly is on"; ok = on (diag { host.use = [ "a" ]; }) == [ "a" ]; }
        { name = "a primitive through a set is on"; ok = on (diag { host.use = [ "s" ]; sets.s.use = [ "a" ]; }) == [ "a" ]; }
        { name = "through nested sets"; ok = on (diag { host.use = [ "s1" ]; sets = { s1.use = [ "s2" ]; s2.use = [ "a" ]; }; }) == [ "a" ]; }
        { name = "a set nobody uses turns nothing on"; ok = on (diag { sets.s.use = [ "a" ]; }) == [ ]; }
        { name = "owned nodes come with their origin"; ok = userOn (diag { host.use = [ "t" ]; }) == [ "t" "t/al" ]; }
        # --- an owned node in `use` (DESIGN §2.2): an error in every kind of file, TOML or Nix;
        # it turns nothing on. `off` may still name it.
        { name = "owned_in_use: in each kind of file and source, alone and next to its origin";
          ok = lib.all (x: let d = diag x; in codes d == [ "owned_in_use" ] && !(lib.elem "t/al" (d.usersOn.u or [ ]))) [
            { host.use = [ "t/al" ]; }
            { user.use = [ "t/al" ]; }
            { onHost.use = [ "t/al" ]; }
            { host.use = [ "s" ]; sets.s.use = [ "t/al" ]; }
            { sets.s.use = [ "t/al" ]; }
            { spec.hosts.H.use = [ "t/al" ]; }
            { spec.users.u.use = [ "t/al" ]; }
            { spec.users.u.on.H.use = [ "t/al" ]; }
            { host.use = [ "s" ]; spec.sets.s.use = [ "t/al" ]; }
          ]
          && (let d = diag { host.use = [ "t" "t/al" ]; }; in codes d == [ "owned_in_use" ] && userOn d == [ "t" "t/al" ]); }
        { name = "owned_in_use: the message names the origin to use instead";
          ok = let m = firstMessage (diag { host.use = [ "t/al" ]; }); in lib.hasInfix "`t/al`" m && lib.hasInfix " `t` " m; }
        { name = "owned_in_use: in a role's part"; ok = rhas "owned_in_use" (rdiag { host = "x"; hosts = three (serverOn "x"); sets.sp = spSet // { roles = spSet.roles // { client.use = [ "t/al" ]; }; }; }); }
        { name = "owned nodes may still be cut"; ok = clean (diag { host = { use = [ "t" ]; off = [ "t/al" ]; }; }) && clean (diag { host.use = [ "s" ]; sets.s = { use = [ "t" ]; off = [ "t/al" ]; }; }); }
        { name = "a user-level primitive used by the host is on for every user";
          ok = let d = diag { host = { use = [ "t" ]; users = [ "u" "v" ]; }; users = { u.data = { }; v.data = { }; }; }; in d.usersOn.u != [ ] && d.usersOn.v != [ ]; }
        { name = "a user uses a user-level primitive: only for them";
          ok = let d = diag { host.users = [ "u" "v" ]; users = { u.data.use = [ "t" ]; v.data = { }; }; }; in lib.elem "t" d.usersOn.u && d.usersOn.v == [ ]; }

        # --- cuts (DESIGN §4.2, §4.3)
        { name = "cut on one path of a diamond, reachable by the other: stays on";
          ok = on (diag { host.use = [ "s1" ]; sets = { s1.use = [ "s2" "s3" ]; s2 = { use = [ "a" ]; off = [ "a" ]; }; s3.use = [ "a" ]; }; }) == [ "a" ]; }
        { name = "a host cut beats every path"; ok = on (diag { host = { use = [ "s2" "s3" ]; off = [ "a" ]; }; sets = { s2.use = [ "a" ]; s3.use = [ "a" ]; }; }) == [ ]; }
        { name = "a set cuts one of its own members"; ok = on (diag { host.use = [ "s" ]; sets.s = { use = [ "a" "c" ]; off = [ "a" ]; }; }) == [ "c" ]; }
        { name = "a set cuts deep inside what it includes"; ok = userOn (diag { host.use = [ "s" ]; sets = { s = { use = [ "k" ]; off = [ "t/al" ]; }; k.use = [ "t" ]; }; }) == [ "t" ]; }
        { name = "diamond: one path cuts a child, the other does not: the child stays on";
          ok = userOn (diag { host.use = [ "s1" "s2" ]; sets = { s1 = { use = [ "t" ]; off = [ "t/al" ]; }; s2.use = [ "t" ]; }; }) == [ "t" "t/al" ]
            && userOn (diag { host.use = [ "s2" "s1" ]; sets = { s1 = { use = [ "t" ]; off = [ "t/al" ]; }; s2.use = [ "t" ]; }; }) == [ "t" "t/al" ]; }
        { name = "a set's cut applies only below it";
          ok = on (diag { host.use = [ "s1" "a" ]; sets.s1 = { use = [ "c" "a" ]; off = [ "a" ]; }; }) == [ "a" "c" ]; }
        { name = "a cut does not change the set itself";
          ok = (diag { host = { use = [ "s" ]; off = [ "a" ]; }; sets.s.use = [ "a" "c" ]; }).detail.sets.s.use == [ "a" "c" ]; }
        { name = "a user cuts a user-level node from the host's tree";
          ok = let d = diag { host = { use = [ "t" ]; users = [ "u" "v" ]; }; users = { u.data.off = [ "t" ]; v.data = { }; }; }; in clean d && d.usersOn.u == [ ] && lib.elem "t" d.usersOn.v; }
        { name = "a user cuts only a fragment"; ok = userOn (diag { host.use = [ "t" ]; user.off = [ "t/al" ]; }) == [ "t" ]; }
        { name = "a user cannot cut a host-level node"; ok = only "scope" (diag { host.use = [ "a" ]; user.off = [ "a" ]; }); }
        { name = "cutting something nothing brings warns"; ok = let d = diag { host.off = [ "c" ]; }; in clean d && warnings d == 1; }
        { name = "unknown node in use"; ok = only "unknown" (diag { host.use = [ "zzz" ]; }); }
        { name = "unknown node in off"; ok = only "unknown" (diag { host.off = [ "zzz" ]; }); }
        { name = "unknown node in a set, even unused"; ok = only "unknown" (diag { sets.s.use = [ "zzz" ]; }); }
        { name = "use that is not a list"; ok = only "type" (diag { host.use = "a"; }); }
        { name = "a set called like a primitive"; ok = only "catalog" (diag { sets.a.use = [ ]; }); }

        # --- dependencies
        { name = "a node whose need is off: error"; ok = only "dependency" (diag { host.use = [ "n" ]; }); }
        { name = "a node whose need is on: fine"; ok = clean (diag { host.use = [ "n" "a" ]; }); }
        { name = "cutting a need breaks its dependent, with an error"; ok = only "dependency" (diag { host = { use = [ "s" ]; off = [ "a" ]; }; sets.s.use = [ "n" "a" ]; }); }

        # --- requirements: what a user's sets bring at host level
        { name = "a user's set brings a host-level node the host lacks"; ok = only "requirement" (diag { user.use = [ "s" ]; sets.s.use = [ "a" ]; }); }
        { name = "the host has it: fine"; ok = clean (diag { host.use = [ "a" ]; user.use = [ "s" ]; sets.s.use = [ "a" ]; }); }
        { name = "the requirement names the path"; ok = lib.hasInfix "s1 → s2 → a" (firstMessage (diag { user.use = [ "s1" ]; sets = { s1.use = [ "s2" ]; s2.use = [ "a" ]; }; })); }
        { name = "a user's set never turns a host-level node on, not even for that user";
          ok = let d = diag { user.use = [ "s" ]; sets.s.use = [ "a" ]; }; in on d == [ ] && !(lib.elem "a" d.usersOn.u); }
        { name = "a user's set asks a host value"; ok = only "requirement" (diag { host.use = [ "a" ]; user.use = [ "s" ]; sets.s.a.e = 5; }); }
        { name = "a user's set asks a host list item that is there"; ok = clean (diag { host = { use = [ "c" ]; c.list = [ "x" "y" ]; }; user.use = [ "s" ]; sets.s.c.list = [ "x" ]; }); }

        # --- values: the nearest decides (DESIGN §5)
        { name = "defaults"; ok = let d = diag { host.use = [ "a" ]; }; in d.host.a.e == 1 && d.users.u.a.u == 10; }
        { name = "a set gives a value"; ok = (diag { host.use = [ "s" ]; sets.s = { use = [ "a" ]; a.e = 5; }; }).host.a.e == 5; }
        { name = "a set beats the sets it contains";
          ok = let d = diag { host.use = [ "s1" ]; sets = { s1 = { use = [ "s2" ]; a.e = 5; }; s2 = { use = [ "a" ]; a.e = 7; }; }; }; in clean d && d.host.a.e == 5; }
        { name = "two sets that do not contain each other and disagree: conflict";
          ok = only "conflict" (diag { host.use = [ "s1" "s2" "a" ]; sets = { s1.a.e = 1; s2.a.e = 2; }; }); }
        { name = "a set containing both decides the conflict";
          ok = let d = diag { host.use = [ "p" ]; sets = { p = { use = [ "s1" "s2" "a" ]; a.e = 9; }; s1.a.e = 1; s2.a.e = 2; }; }; in clean d && d.host.a.e == 9; }
        { name = "the own file decides the conflict"; ok = let d = diag { host = { use = [ "s1" "s2" "a" ]; a.e = 9; }; sets = { s1.a.e = 1; s2.a.e = 2; }; }; in clean d && d.host.a.e == 9; }
        { name = "the conflict message says where to decide"; ok = lib.hasInfix "hosts/H/host.toml" (firstMessage (diag { host.use = [ "s1" "s2" "a" ]; sets = { s1.a.e = 1; s2.a.e = 2; }; })); }
        { name = "two agreeing sets: no conflict"; ok = clean (diag { host.use = [ "s1" "s2" "a" ]; sets = { s1.a.e = 3; s2.a.e = 3; }; }); }
        { name = "the own file beats a set: a deviation, not a warning";
          ok = let d = diag { host = { use = [ "s" ]; a.e = 7; }; sets.s = { use = [ "a" ]; a.e = 5; }; }; in
            clean d && d.host.a.e == 7 && warnings d == 0 && d.detail.deviations == [ { ref = "a.e"; value = 7; set_value = 5; set = "s"; file = "hosts/H/host.toml"; } ]; }
        { name = "the own file agreeing with the set: no deviation"; ok = (diag { host = { use = [ "s" ]; a.e = 5; }; sets.s = { use = [ "a" ]; a.e = 5; }; }).detail.deviations == [ ]; }
        { name = "a cut set gives no values"; ok = (diag { host = { use = [ "s" "a" ]; off = [ "s" ]; }; sets.s.a.e = 5; }).host.a.e == 1; }
        { name = "the source says which set and by which path";
          ok = let
            d = diag { host.use = [ "s1" ]; sets = { s1.use = [ "s2" ]; s2 = { use = [ "a" ]; a.e = 5; }; }; };
            w = lib.findFirst (x: x.wins) null d.detail.host.a.e.layers;
          in w.source.set == "s2" && w.source.via == [ "s1" "s2" ] && w.source.attached_in == "hosts/H/host.toml"; }
        { name = "user values: user file beats sets, user@host beats user file";
          ok = let d = diag { host.use = [ "s" ]; sets.s = { use = [ "a" ]; a.u = 20; }; user.a.u = 30; onHost.a.u = 40; }; in d.users.u.a.u == 40; }
        { name = "one user's values do not touch another";
          ok = let d = diag { host = { use = [ "a" ]; users = [ "u" "v" ]; }; users = { u.data.a.u = 20; v.data = { }; }; }; in d.users.u.a.u == 20 && d.users.v.a.u == 10; }

        # --- union
        { name = "union of sets and file";
          ok = let d = diag { host = { use = [ "s1" "s2" ]; c.list = [ "z" "x" ]; }; sets = { s1 = { use = [ "c" ]; c.list = [ "x" ]; }; s2.c.list = [ "y" "x" ]; }; }; in clean d && d.host.c.list == [ "x" "y" "z" ]; }
        { name = "user union from host sets and user sets";
          ok = (diag { host.use = [ "s1" ]; user = { use = [ "s2" ]; c.mine = [ "z" ]; }; sets = { s1 = { use = [ "c" ]; c.mine = [ "x" ]; }; s2.c.mine = [ "y" ]; }; }).users.u.c.mine == [ "x" "y" "z" ]; }
        { name = "catalog: union on a type that is not a list"; ok = lib.length (validate [ (a // { slots = a.slots // { e = a.slots.e // { merge = "union"; }; }; }) ]) == 1; }
        { name = "catalog: unknown merge"; ok = lib.length (validate [ (c // { slots = c.slots // { list = c.slots.list // { merge = "sum"; }; }; }) ]) == 1; }

        # --- keys: maps merged key by key (DESIGN §5). Every layer adds its keys; for each
        # key the nearest layer that gives it decides; nothing nearer removes a key.
        { name = "keys: a user file adds a key, the default's key stays";
          ok = let d = diag { host.use = [ "m" ]; user.m.apps.kitty = "e"; }; in clean d && d.users.u.m.apps == { base = "d"; kitty = "e"; }; }
        { name = "keys: user@host overrides one key, the user file's other keys stay";
          ok = let d = diag { host.use = [ "m" ]; user.m.apps = { kitty = "e"; foot = "f"; }; onHost.m.apps.kitty = "h"; }; in
            clean d && d.users.u.m.apps == { base = "d"; foot = "f"; kitty = "h"; }; }
        { name = "keys: a nearer layer overrides a default key, and only that key";
          ok = (diag { host.use = [ "m" ]; user.m.apps.base = "mine"; }).users.u.m.apps == { base = "mine"; }; }
        { name = "keys: an empty map adds nothing and removes nothing";
          ok = let d = diag { host.use = [ "m" ]; user.m.apps = { }; }; ls = d.detail.users.u.detail.m.apps.layers; in
            clean d && d.users.u.m.apps == { base = "d"; }
            && map (l: { inherit (l) level wins keys; }) ls == [ { level = 0; wins = true; keys = [ "base" ]; } { level = 2; wins = false; keys = [ ]; } ]; }
        { name = "keys: a default with no keys and no layer gives an empty map";
          ok = let d = diag { host.use = [ "m" ]; }; in clean d && d.users.u.m.here == { } && d.detail.users.u.detail.m.here.defined; }
        { name = "keys: each layer lists the keys it decides; it wins when it decides one";
          ok = let
            d = diag { host = { use = [ "s" ]; m.ports.db = 6000; }; sets.s = { use = [ "m" ]; m.ports = { db = 5432; cache = 6379; }; }; };
            ls = d.detail.host.m.ports.layers;
          in clean d && d.host.m.ports == { web = 80; db = 6000; cache = 6379; }
            && map (l: { inherit (l) level wins keys; k = l.source.kind; }) ls == [
              { level = 0; wins = true; keys = [ "web" ]; k = "default"; }
              { level = 1; wins = true; keys = [ "cache" ]; k = "set"; }
              { level = 2; wins = true; keys = [ "db" ]; k = "file"; } ]; }
        { name = "keys: a file overriding a set's key is a deviation of that key, not a warning";
          ok = let d = diag { host = { use = [ "s" ]; m.ports = { db = 6000; extra = 1; }; }; sets.s = { use = [ "m" ]; m.ports = { db = 5432; cache = 6379; }; }; }; in
            clean d && warnings d == 0
            && d.detail.deviations == [ { ref = "m.ports"; key = "db"; value = 6000; set_value = 5432; set = "s"; file = "hosts/H/host.toml"; } ]; }
        { name = "keys: a file giving a set's key the same value, or a key no set gives: no deviation";
          ok = (diag { host = { use = [ "s" ]; m.ports = { db = 5432; extra = 1; }; }; sets.s = { use = [ "m" ]; m.ports.db = 5432; }; }).detail.deviations == [ ]; }
        { name = "keys: user deviations per key, from user@host and from the user file";
          ok = let d = diag { host.use = [ "s" ]; sets.s = { use = [ "m" ]; m.apps = { kitty = "a"; foot = "b"; }; }; user.m.apps.kitty = "e"; onHost.m.apps.foot = "x"; }; in
            clean d && map (x: { inherit (x) key value set_value file; }) d.detail.users.u.deviations == [
              { key = "foot"; value = "x"; set_value = "b"; file = "users/u/on/H.toml"; }
              { key = "kitty"; value = "e"; set_value = "a"; file = "users/u/user.toml"; } ]; }
        { name = "keys: two sets giving different keys add up, no conflict";
          ok = let d = diag { host.use = [ "s1" "s2" "m" ]; sets = { s1.m.ports.a = 1; s2.m.ports.b = 2; }; }; in clean d && d.host.m.ports == { web = 80; a = 1; b = 2; }; }
        { name = "keys: two sets that do not contain each other and disagree on one key: a conflict on that key only";
          ok = let d = diag { host.use = [ "s1" "s2" "m" ]; sets = { s1.m.ports = { a = 1; same = 3; own = 4; }; s2.m.ports = { a = 2; same = 3; }; }; }; in
            only "conflict" d && lib.hasInfix "`m.ports.a`" (firstMessage d) && lib.hasInfix "hosts/H/host.toml" (firstMessage d)
            && d.host.m.ports ? same && d.host.m.ports ? own && d.host.m.ports ? web && d.host.m.ports.same == 3 && d.host.m.ports.own == 4; }
        { name = "keys: each conflicting key is its own error";
          ok = codes (diag { host.use = [ "s1" "s2" "m" ]; sets = { s1.m.ports = { a = 1; b = 1; }; s2.m.ports = { a = 2; b = 2; }; }; }) == [ "conflict" "conflict" ]; }
        { name = "keys: a set containing both decides the conflicting key";
          ok = let d = diag { host.use = [ "p" ]; sets = { p = { use = [ "s1" "s2" "m" ]; m.ports.a = 9; }; s1.m.ports = { a = 1; b = 5; }; s2.m.ports.a = 2; }; }; in
            clean d && d.host.m.ports == { web = 80; a = 9; b = 5; }; }
        { name = "keys: the own file decides the conflicting key, as a deviation";
          ok = let d = diag { host = { use = [ "s1" "s2" "m" ]; m.ports.a = 9; }; sets = { s1.m.ports.a = 1; s2.m.ports.a = 2; }; }; in
            clean d && d.host.m.ports.a == 9 && map (x: x.key) d.detail.deviations == [ "a" ]; }
        { name = "keys: a set beats the sets it contains key by key, and their other keys stay";
          ok = let d = diag { host.use = [ "s1" ]; sets = { s1 = { use = [ "s2" ]; m.ports.a = 1; }; s2 = { use = [ "m" ]; m.ports = { a = 2; b = 3; }; }; }; }; in
            clean d && d.host.m.ports == { web = 80; a = 1; b = 3; }; }
        { name = "keys: the user's file overrides the conflicting key of the user's sets";
          ok = let d = diag { host.use = [ "m" ]; user = { use = [ "s1" "s2" ]; m.apps.k = "mine"; }; sets = { s1.m.apps.k = "x"; s2.m.apps.k = "y"; }; }; in
            clean d && d.users.u.m.apps == { base = "d"; k = "mine"; }; }
        { name = "keys: a user's set asks host map keys: met when each key has that value";
          ok = clean (diag { host = { use = [ "m" ]; m.ports.db = 1; }; user.use = [ "s" ]; sets.s.m.ports.db = 1; })
            && clean (diag { host.use = [ "m" ]; user.use = [ "s" ]; sets.s.m.ports.web = 80; })
            && only "requirement" (diag { host = { use = [ "m" ]; m.ports.db = 1; }; user.use = [ "s" ]; sets.s.m.ports.db = 2; })
            && only "requirement" (diag { host.use = [ "m" ]; user.use = [ "s" ]; sets.s.m.ports.db = 1; }); }
        { name = "keys: one user's keys do not reach another";
          ok = let d = diag { host = { use = [ "m" ]; users = [ "u" "v" ]; }; users = { u.data.m.apps.k = "x"; v.data = { }; }; }; in
            d.users.u.m.apps == { base = "d"; k = "x"; } && d.users.v.m.apps == { base = "d"; }; }
        { name = "keys: a value that is not a map is a type error, as for any slot";
          ok = only "type" (diag { host.use = [ "m" ]; user.m.apps = "x"; }); }
        { name = "catalog: keys on a type that is not a map";
          ok = let bad = validate [ (a // { slots = a.slots // { e = a.slots.e // { merge = "keys"; }; }; }) ]; in
            lib.length bad == 1 && (lib.head bad).code == "catalog" && lib.hasInfix "`e`" (lib.head bad).message; }
        { name = "catalog: keys on a list is not a map either";
          ok = lib.length (validate [ (c // { slots = c.slots // { list = c.slots.list // { merge = "keys"; }; }; }) ]) == 1; }
        { name = "catalog: keys on attrsOf, lazyAttrsOf and attrs";
          ok = lib.all (ty: validate [ (m // { slots.x = { scope = "host"; type = ty; default = { }; merge = "keys"; }; }) ] == [ ])
            [ (types.attrsOf types.int) (types.lazyAttrsOf types.str) types.attrs ]; }
        { name = "catalog: a broken keys default does not make diagnose throw";
          ok = let d = diag { catalog = [ (m // { slots.apps = m.slots.apps // { default = "x"; }; }) ]; host.use = [ "m" ]; user.m.apps.k = "v"; }; in
            !(fails d.users) && d.users.u.m.apps == { k = "v"; }; }

        # --- spec errors
        { name = "unknown primitive table"; ok = only "unknown" (diag { host.zzz.x = true; }); }
        { name = "unknown slot"; ok = only "unknown" (diag { user.a.zzz = 1; }); }
        { name = "primitive that is not a table"; ok = only "shape" (diag { host.a = 3; }); }
        { name = "value of another type"; ok = only "type" (diag { host = { use = [ "a" ]; a.e = "five"; }; }); }
        { name = "users missing"; ok = only "missing" (C.diagnose { catalog = map declare fx; host = "H"; hostData = { }; users = { }; }); }
        { name = "users not a list"; ok = only "type" (C.diagnose { catalog = map declare fx; host = "H"; hostData.users = "u"; users = { }; }); }
        { name = "every error at once, from different files"; ok = codes (diag { host.a.u = 1; user.a.e = 1; onHost.zzz = { }; }) == [ "scope" "scope" "unknown" ]; }
        { name = "every error at once, from one file"; ok = lib.sort (x: y: x < y) (codes (diag { host = { a.u = 1; a.e = "x"; zzz = { }; }; })) == [ "scope" "type" "unknown" ]; }
        { name = "the scope message says which file it goes in"; ok = lib.hasInfix "users/u/user.toml" (firstMessage (diag { host.a.u = 1; })); }
        { name = "cycles: two sets, one error"; ok = only "cycle" (diag { sets = { s1.use = [ "s2" ]; s2.use = [ "s1" ]; }; }); }
        { name = "cycles: a set including itself"; ok = only "cycle" (diag { sets.s1.use = [ "s1" ]; }); }
        { name = "cycles: three sets used by the host, one error"; ok = only "cycle" (diag { host.use = [ "s1" ]; sets = { s1.use = [ "s2" ]; s2.use = [ "s3" ]; s3.use = [ "s1" ]; }; }); }
        { name = "diamond: the same set by two paths, no error"; ok = clean (diag { host.use = [ "s1" ]; sets = { s1.use = [ "s2" "s3" ]; s2.use = [ "s4" ]; s3.use = [ "s4" ]; s4.use = [ "a" ]; }; }); }
        { name = "description only in sets"; ok = clean (diag { sets.s.description = "hi"; }) && only "unknown" (diag { host.description = "hi"; }); }

        # --- required slots count only when the primitive is on
        { name = "required, no value, off: no error"; ok = clean (diag { }); }
        { name = "required user slot, on: error"; ok = codes (diag { host = { use = [ "b" ]; b.ofHost = "x"; }; }) == [ "missing" ]; }
        { name = "required host slot, on: error"; ok = codes (diag { host.use = [ "b" ]; user.b.required = "x"; }) == [ "missing" ]; }
        { name = "required given"; ok = clean (diag { host = { use = [ "b" ]; b.ofHost = "x"; }; onHost.b.required = "x"; }); }

        # --- two halves: the host switches the system half, the user the home half
        { name = "two halves, a user brings it: home half on for them, system half off, no error";
          ok = let d = diag { user = { use = [ "w" ]; w.mine = [ "x" ]; }; }; in clean d && lib.elem "w" (userOn d) && !(lib.elem "w" (on d)); }
        { name = "two halves, the host uses it, a user cuts it: system half stays, home half off";
          ok = let d = diag { host.use = [ "w" ]; user.off = [ "w" ]; }; in clean d && lib.elem "w" (on d) && !(lib.elem "w" (userOn d)); }
        { name = "only a system half: a user still cannot cut it"; ok = only "scope" (diag { host.use = [ "a" ]; user.off = [ "a" ]; }); }
        { name = "only a system half: a user's use of it is still a requirement"; ok = only "requirement" (diag { user.use = [ "a" ]; }); }
        # --- a cut knows the file that declares it (`by`), not only where its path started
        { name = "cut by: the host's own off is the host file";
          ok = let d = diag { host = { use = [ "s" ]; off = [ "c" ]; }; sets.s.use = [ "a" "c" ]; }; in
            map (h: { inherit (h) name by; }) d.detail.tree.cutHits == [ { name = "c"; by = "hosts/H/host.toml"; } ]; }
        { name = "cut by: a set's own off is the set file, though the path starts in the host";
          ok = let d = diag { host.use = [ "s" ]; sets.s = { use = [ "a" "c" ]; off = [ "c" ]; }; }; in
            map (h: { inherit (h) name file by; }) d.detail.tree.cutHits == [ { name = "c"; file = "hosts/H/host.toml"; by = "sets/s.toml"; } ]; }
        { name = "cut by: a user's cut in on/<H>.toml names that file, and off_by_file splits the two files";
          ok = let d = diag { user = { use = [ "s" ]; off = [ "w" ]; }; onHost.off = [ "t" ]; sets.s.use = [ "t" "w" ]; }; u = d.detail.users.u; in
            lib.sort (x: y: x.name < y.name) (map (h: { inherit (h) name by; }) u.tree.cutHits)
              == [ { name = "t"; by = "users/u/on/H.toml"; } { name = "w"; by = "users/u/user.toml"; } ]
            && u.offByFile == { user = [ "w" ]; "user@host" = [ "t" ]; }; }
        { name = "the host cuts a node only its user brings: it is off and the cut is not dead";
          ok = let d = diag { host.off = [ "t" ]; user.use = [ "t" ]; }; in clean d && !(lib.elem "t" (userOn d)) && warnings d == 0; }

        # --- dead spec
        { name = "host file tunes a primitive that is off: warning"; ok = let d = diag { host.a.e = 5; }; in clean d && warnings d == 1; }
        { name = "user@host file tunes a primitive that is off: warning"; ok = let d = diag { onHost.a.u = 5; }; in clean d && warnings d == 1; }
        { name = "user file for a primitive that is off: no warning (the user travels)"; ok = (diag { user.a.u = 5; }).warnings == [ ]; }
        { name = "tuned primitive that is on: no warning"; ok = (diag { host = { use = [ "a" ]; a.e = 5; }; }).warnings == [ ]; }

        # --- catalog
        { name = "fixture catalogs without errors"; ok = C.validateCatalog C.catalog == [ ] && validate fx == [ ]; }
        { name = "catalog: invalid scope"; ok = lib.length (validate [ (a // { slots = a.slots // { e = a.slots.e // { scope = "world"; }; }; }) ]) == 1; }
        { name = "catalog: default of another type"; ok = lib.length (validate [ (a // { slots = a.slots // { e = a.slots.e // { default = "one"; }; }; }) ]) == 1; }
        { name = "catalog: invalid kind"; ok = lib.length (validate [ (a // { kind = "ecosystem"; }) ]) == 1; }
        { name = "catalog: reserved name"; ok = lib.length (validate [ (a // { name = "use"; }) ]) == 1; }
        { name = "catalog: name with a slash"; ok = lib.length (validate [ (a // { name = "a/b"; }) ]) == 1; }
        { name = "catalog: repeated name"; ok = lib.length (validate [ a a ]) == 1; }
        { name = "catalog: unknown need"; ok = lib.length (validate [ (n // { needs = [ "zzz" ]; }) ]) == 1; }
        { name = "catalog: owned node of an unknown kind"; ok = lib.length (validate [ (t // { owns.al = { kind = "plugin"; }; }) ]) == 1; }
        { name = "catalog: owned node with a system half under a per-user origin"; ok = lib.length (validate [ (t // { owns.al = { kind = "fragment"; nixos = dummy; }; }) ]) == 1; }

        # --- visibility: a half does not see the host or the user
        { name = "good half, on: mounted and reads its slots"; ok = gives "mounted:7" (evaluate { half = H + "/good.nix"; e = 7; }); }
        { name = "good half, off: not mounted"; ok = gives "not-mounted" (evaluate { half = H + "/good.nix"; isOn = false; }); }
        { name = "half asking for host: does not compile"; ok = fails (evaluate { half = H + "/asks-host.nix"; }); }
        { name = "half asking for username: does not compile"; ok = fails (evaluate { half = H + "/asks-username.nix"; }); }
        { name = "half asking for osConfig: does not compile"; ok = fails (evaluate { half = H + "/asks-osconfig.nix"; }); }
        { name = "half asking for specialArgs: does not compile"; ok = fails (evaluate { half = H + "/asks-specialargs.nix"; }); }
        { name = "half looking for host in its arguments: does not find it"; ok = gives "no-host" (evaluate { half = H + "/sneaks-host.nix"; }); }
        { name = "half asking for another specialArg (system): does not compile"; ok = fails (evaluate { half = H + "/asks-system.nix"; }); }
        { name = "half asking for inputs: gets the instance's, not specialArgs'";
          ok = gives "from-instance" (evaluate { half = H + "/asks-inputs.nix"; compiler = mkWith { inputs.tool = "from-instance"; } "en"; }); }
        { name = "half asking for inputs, instance gives none: an empty set"; ok = gives "none" (evaluate { half = H + "/asks-inputs.nix"; }); }
        { name = "half declaring options: does not compile"; ok = fails (evaluate { half = H + "/declares-options.nix"; }); }
        { name = "half that is not a function: does not compile"; ok = fails (evaluate { half = H + "/not-a-function.nix"; }); }

        # --- legacy nodes (DESIGN §12)
        { name = "legacy: on its own host it is one node, on, without errors";
          ok = let d = diag { catalog = fx ++ [ l ]; host.use = [ "l" ]; }; in clean d && on d == [ "l" ]; }
        { name = "legacy: used on a host not in legacyOf is an error";
          ok = only "legacy_host" (diag { catalog = fx ++ [ (l // { legacyOf = [ "other" ]; }) ]; host.use = [ "l" ]; }); }
        { name = "legacy: through a set, the error names the path and the file that brought it";
          ok = let d = diag { catalog = fx ++ [ (l // { legacyOf = [ "other" ]; }) ]; host.use = [ "s" ]; sets.s.use = [ "l" "a" ]; }; in
            only "legacy_host" d && lib.hasInfix "s → l" (firstMessage d) && (lib.head d.errors).file == "hosts/H/host.toml"; }
        { name = "legacy: cut on the wrong host, no error";
          ok = let d = diag { catalog = fx ++ [ (l // { legacyOf = [ "other" ]; }) ]; host = { use = [ "s" ]; off = [ "l" ]; }; sets.s.use = [ "l" "a" ]; }; in clean d && on d == [ "a" ]; }
        { name = "legacy: a user bringing a home-half legacy node to the wrong host is an error in their file";
          ok = let d = diag { catalog = fx ++ [ (lh // { legacyOf = [ "other" ]; }) ]; user.use = [ "lh" ]; }; in
            only "legacy_host" d && (lib.head d.errors).file == "users/u/user.toml"; }
        { name = "legacy: a home-half legacy node is on for the user who brings it";
          ok = let d = diag { catalog = fx ++ [ lh ]; user.use = [ "lh" ]; }; in clean d && userOn d == [ "lh" ]; }
        { name = "legacy_shape: slots"; ok = map (e: e.code) (validate [ (l // { slots.x = { scope = "host"; type = types.int; default = 0; }; }) ]) == [ "legacy_shape" ]; }
        { name = "legacy_shape: owned nodes"; ok = map (e: e.code) (validate [ (l // { owns.x = { kind = "fragment"; }; }) ]) == [ "legacy_shape" ]; }
        { name = "legacy_shape: no half"; ok = map (e: e.code) (validate [ (removeAttrs l [ "nixos" ]) ]) == [ "legacy_shape" ]; }
        { name = "legacy_shape: a half that is not a path"; ok = map (e: e.code) (validate [ (l // { nixos = "./config.nix"; }) ]) == [ "legacy_shape" ]; }
        { name = "legacy_shape: a half that does not exist"; ok = map (e: e.code) (validate [ (l // { nixos = ./halves/nowhere.nix; }) ]) == [ "legacy_shape" ]; }
        { name = "legacy_shape: no legacyOf"; ok = map (e: e.code) (validate [ (removeAttrs l [ "legacyOf" ]) ]) == [ "legacy_shape" ]; }
        { name = "legacy_shape: an empty legacyOf"; ok = map (e: e.code) (validate [ (l // { legacyOf = [ ]; }) ]) == [ "legacy_shape" ]; }
        { name = "legacy_shape: legacyOf on another kind"; ok = map (e: e.code) (validate [ (a // { legacyOf = [ "H" ]; }) ]) == [ "legacy_shape" ]; }
        { name = "legacy_shape: a well-formed legacy node"; ok = validate [ l lh ] == [ ]; }
        { name = "legacy: cut, its module is not mounted at all"; ok = gives "not-mounted" (evalLegacy false); }
        { name = "legacy: on, its module is mounted as it is (asks a specialArg, imports a file)"; ok = gives "legacy for alice|imported" (evalLegacy true); }

        # --- single writer
        { name = "another module writes a slot: does not compile"; ok = fails (evaluate { half = H + "/good.nix"; extra = [ { t.a.e = 9; } ]; }); }
        { name = "another module forces a slot with mkForce: does not compile"; ok = fails (evaluate { half = H + "/good.nix"; extra = [ { t.a.e = lib.mkForce 9; } ]; }); }
      ];

      # Exhaustive precedence for a user slot (a.u): every combination of present
      # layers; the nearest present one wins.
      layerValue = { set = 20; user = 30; onHost = 40; };
      subsets = xs: if xs == [ ] then [ [ ] ] else
        let rest = subsets (lib.tail xs); in rest ++ map (r: [ (lib.head xs) ] ++ r) rest;
      order = [ "set" "user" "onHost" ];
      precedence = map (present:
        let
          has = x: lib.elem x present;
          d = diag {
            host.use = [ "a" ];
            user = lib.optionalAttrs (has "set") { use = [ "s" ]; } // lib.optionalAttrs (has "user") { a.u = layerValue.user; };
            onHost = lib.optionalAttrs (has "onHost") { a.u = layerValue.onHost; };
            sets.s.a.u = layerValue.set;
          };
          want = lib.foldl' (v: x: if has x then layerValue.${x} else v) 10 order;
        in {
          name = "precedence with [${lib.concatStringsSep " " present}] -> ${toString want}";
          ok = clean d && d.users.u.a.u == want;
        }) (subsets order);

      # Exhaustive precedence per key, for a `keys` map (m.apps): every combination of
      # layers giving the shared key `k`, each also giving a key of its own. The nearest
      # present decides `k`, every layer's own key is there, and so is the default's.
      keysPrecedence = map (present:
        let
          has = x: lib.elem x present;
          give = x: lib.optionalAttrs (has x) { m.apps = { k = "from-${x}"; "own-${x}" = x; }; };
          d = diag {
            host.use = [ "m" ];
            user = lib.optionalAttrs (has "set") { use = [ "s" ]; } // give "user";
            onHost = give "onHost";
            sets.s = give "set";
          };
          want = { base = "d"; } // lib.optionalAttrs (present != [ ]) { k = "from-${lib.last (lib.filter has order)}"; }
            // lib.listToAttrs (map (x: lib.nameValuePair "own-${x}" x) present);
        in {
          name = "keys precedence with [${lib.concatStringsSep " " present}] -> k = ${want.k or "-"}";
          ok = clean d && d.users.u.m.apps == want;
        }) (subsets order);

      # --- Nix as a spec source (SPEC §2.6). A spec is written as files (TOML-shaped
      # data); `splitWith pick` sends each piece of it (a frame key, a slot, a list
      # item) to TOML or to Nix, and `diagSplit` compiles the result.
      splitWith = pick: e:
        let
          go = path: v:
            # A side that gets nothing of a list or a table does not write it at all.
            if lib.isList v && v != [ ] then
              let
                items = lib.imap0 (i: x: { inherit x; side = pick "${path}#${toString i}"; }) v;
                part = no: let xs = map (y: y.x) (lib.filter (y: y.side != no) items); in if xs == [ ] then null else xs;
              in { t = part "nix"; n = part "toml"; }
            else if builtins.isAttrs v && v != { } then
              let
                parts = lib.mapAttrs (k: go "${path}.${k}") v;
                part = f: let x = lib.filterAttrs (_: y: y != null) (lib.mapAttrs (_: f) parts); in if x == { } then null else x;
              in { t = part (x: x.t); n = part (x: x.n); }
            else let side = pick path; in
              { t = if side != "nix" then v else null; n = if side != "toml" then v else null; };
          r = go "" e;
        in { t = if r.t == null then { } else r.t; n = if r.n == null then { } else r.n; };
      # A tiny deterministic hash of a path, for splits that are neither all nor nothing.
      hashOf = str: lib.foldl' (a: c: lib.mod (a * 31 + c) 1000003) 7 (map lib.strings.charToInt (lib.stringToCharacters str));
      picks = {
        toml = _: "toml";
        nix = _: "nix";
        both = _: "both";
        odd = path: if lib.mod (hashOf path) 2 == 0 then "toml" else "nix";
        even = path: if lib.mod (hashOf path) 2 == 0 then "nix" else "toml";
        thirds = path: lib.elemAt [ "toml" "nix" "both" ] (lib.mod (hashOf path) 3);
      };
      diagSplit = pick: full:
        let
          host = splitWith pick full.host;
          user = splitWith pick (full.user or { });
          onHost = splitWith pick (full.onHost or { });
          sets = lib.mapAttrs (_: splitWith pick) (full.sets or { });
        in C.diagnose {
          catalog = map declare fx;
          host = "H";
          hostData = host.t;
          users.u = { data = user.t; dataOnHost = onHost.t; };
          sets = lib.mapAttrs (_: x: x.t) sets;
          spec = {
            hosts.H = host.n;
            users.u = user.n // { on.H = onHost.n; };
            sets = lib.mapAttrs (_: x: x.n) sets;
          };
        };
      sorted = lib.sort (x: y: x < y);
      # What the modules and the graph get, without where it came from.
      fingerprint = d: {
        errors = sorted (codes d);
        warnings = warnings d;
        on = on d;
        usersOn = lib.mapAttrs (_: sorted) d.usersOn;
        # Union lists as sets: splitting a file reorders its layers.
        host = lib.mapAttrs (_: lib.mapAttrs (_: v: if lib.isList v then sorted v else v)) d.host;
        users = lib.mapAttrs (_: lib.mapAttrs (_: lib.mapAttrs (_: v: if lib.isList v then sorted v else v))) d.users;
        deviations = map (x: removeAttrs x [ "file" ]) d.detail.deviations;
        defined = lib.mapAttrs (_: lib.mapAttrs (_: r: r.defined)) d.detail.host;
      };
      fullSpec = {
        host = { users = [ "u" ]; use = [ "s1" "c" "t" "m" ]; off = [ "t/al" ]; a.e = 5; c.list = [ "x" "w" ]; m.ports = { db = 6; q = 1; }; };
        user = { use = [ "w" ]; a.u = 20; c.mine = [ "m" "k" ]; t.x = 3; w.mine = [ "p" ]; m.apps = { kitty = "k"; foot = "f"; }; };
        onHost = { a.ue = 200; c.mine = [ "n" ]; m.apps.kitty = "h"; m.here = { x = 1; y = 2; }; };
        sets = {
          s1 = { description = "one"; use = [ "a" "s2" ]; c.list = [ "y" ]; a.u = 21; m.ports = { db = 5; cache = 7; }; m.apps = { kitty = "s"; zsh = "z"; }; };
          s2 = { use = [ "n" ]; a.e = 7; c.list = [ "z" "y" ]; off = [ "zz" ]; m.ports.cache = 8; };
          zz.use = [ "b" ];
        };
      };
      brokenSpec = {
        host = { users = [ "u" ]; use = [ "a" "nope" ]; a.zzz = 1; a.u = 1; };
        user = { a.u = "x"; zzz.y = 1; };
        onHost = { a = 3; };
        sets.s1 = { use = [ "gone" ]; a.e = "five"; };
      };
      allLayers = d: lib.concatMap (np: lib.concatMap (h: d.detail.host.${np}.${h}.layers) (builtins.attrNames d.detail.host.${np})) (builtins.attrNames d.detail.host)
        ++ lib.concatMap (np: lib.concatMap (h: d.detail.users.u.detail.${np}.${h}.layers) (builtins.attrNames d.detail.users.u.detail.${np})) (builtins.attrNames d.detail.users.u.detail);
      kindsOf = d: lib.unique (map (l: l.source.kind + lib.optionalString (l.source ? attr) "+nix") (allLayers d));
      reference = fingerprint (diagSplit picks.toml fullSpec);
      # One conflicting slot per kind of file, written both ways round.
      conflictCases = [
        { name = "host"; toml = { host.a.e = 1; }; nix = { hosts.H.a.e = 2; }; swap = { host.a.e = 2; }; swapNix = { hosts.H.a.e = 1; }; }
        { name = "user"; toml = { user.a.u = 1; }; nix = { users.u.a.u = 2; }; swap = { user.a.u = 2; }; swapNix = { users.u.a.u = 1; }; }
        { name = "user@host"; toml = { onHost.a.ue = 1; }; nix = { users.u.on.H.a.ue = 2; }; swap = { onHost.a.ue = 2; }; swapNix = { users.u.on.H.a.ue = 1; }; }
        { name = "set"; toml = { sets.s.a.e = 1; }; nix = { sets.s.a.e = 2; }; swap = { sets.s.a.e = 2; }; swapNix = { sets.s.a.e = 1; }; }
      ];
      withHostUse = x: x // { host = (x.host or { }) // { use = [ "a" "s" ]; }; sets = { s = { }; } // (x.sets or { }); };
      conflictTests = lib.concatMap (k:
        let
          one = diag (withHostUse (k.toml // { spec = k.nix; }));
          other = diag (withHostUse (k.swap // { spec = k.swapNix; }));
          ref = if k.name == "host" || k.name == "set" then "e" else if k.name == "user" then "u" else "ue";
          valueOf = d: if ref == "e" then d.host.a.e else d.users.u.a.${ref};
        in [
          { name = "source conflict (${k.name}): one error, either way round, the TOML value stays";
            ok = only "source_conflict" one && only "source_conflict" other && valueOf one == 1 && valueOf other == 2; }
        ]) conflictCases;

      nixTests = conflictTests ++ map (mode: {
        name = "split ${mode}: the same values, nodes, errors and deviations as all in TOML";
        ok = fingerprint (diagSplit picks.${mode} fullSpec) == reference && reference.errors == [ ];
      }) [ "nix" "both" "odd" "even" "thirds" ] ++ map (mode: {
        name = "split ${mode} of a broken spec: the same error codes as all in TOML";
        ok = sorted (codes (diagSplit picks.${mode} brokenSpec)) == sorted (codes (diagSplit picks.toml brokenSpec))
          && codes (diagSplit picks.toml brokenSpec) != [ ];
      }) [ "nix" "odd" "even" ] ++ [
        { name = "nix sources: all in TOML gives file layers, all in Nix nix layers";
          ok = sorted (kindsOf (diagSplit picks.toml fullSpec)) == [ "default" "file" "set" ]
            && sorted (kindsOf (diagSplit picks.nix fullSpec)) == [ "default" "nix+nix" "set+nix" ]; }
        { name = "nix: a host only in Nix compiles"; ok = clean (C.diagnose { catalog = map declare fx; host = "H"; hostData = { }; users = { }; spec.hosts.H = { users = [ "u" ]; use = [ "a" ]; }; spec.users.u = { }; }); }
        { name = "nix: the users a host lists in Nix are hosted";
          ok = let d = C.diagnose { catalog = map declare fx; host = "H"; hostData = { users = [ "u" ]; }; users = { u.data = { }; }; spec.hosts.H.users = [ "v" ]; spec.users.v.a.u = 3; }; in
            clean d && builtins.attrNames d.users == [ "u" "v" ] && d.users.v.a.u == 3; }
        { name = "nix: use lists join"; ok = on (diag { host.use = [ "a" ]; spec.hosts.H.use = [ "c" ]; }) == [ "a" "c" ]; }
        { name = "nix: a cut in Nix cuts what TOML brings"; ok = on (diag { host.use = [ "a" "c" ]; spec.hosts.H.off = [ "c" ]; }) == [ "a" ]; }
        { name = "nix: union slots join both sides, each its own layer";
          ok = let d = diag { host = { use = [ "c" ]; c.list = [ "x" ]; }; spec.hosts.H.c.list = [ "y" "x" ]; }; in
            clean d && sorted d.host.c.list == [ "x" "y" ]
            && map (l: l.source.kind) d.detail.host.c.list.layers == [ "default" "nix" "file" ]; }
        { name = "nix: keys maps join key by key, each side its own layer";
          ok = let d = diag { host = { use = [ "m" ]; m.ports.a = 1; }; spec.hosts.H.m.ports = { b = 2; a = 1; }; }; ls = d.detail.host.m.ports.layers; in
            clean d && d.host.m.ports == { web = 80; a = 1; b = 2; }
            && map (l: { k = l.source.kind; inherit (l) keys; }) ls == [ { k = "default"; keys = [ "web" ]; } { k = "nix"; keys = [ "b" ]; } { k = "file"; keys = [ "a" ]; } ]; }
        { name = "nix: a key both sides give differently is source_conflict on that key; the TOML value stays";
          ok = let d = diag { host = { use = [ "m" ]; m.ports = { a = 1; c = 3; }; }; spec.hosts.H.m.ports = { a = 2; b = 2; }; }; in
            only "source_conflict" d && lib.hasInfix "`m.ports.a`" (firstMessage d) && d.host.m.ports == { web = 80; a = 1; b = 2; c = 3; }; }
        { name = "nix: keys of a set's map join across sides, and still conflict with another set per key";
          ok = let d = diag { host.use = [ "s1" "s2" "m" ]; sets.s1.m.ports.a = 1; spec.sets.s1.m.ports.b = 2; spec.sets.s2.m.ports.b = 3; }; in
            only "conflict" d && lib.hasInfix "`m.ports.b`" (firstMessage d) && d.host.m.ports ? a; }
        { name = "nix: the same single value on both sides is no conflict; both layers, the TOML one wins";
          ok = let d = diag { host = { use = [ "a" ]; a.e = 4; }; spec.hosts.H.a.e = 4; }; ls = d.detail.host.a.e.layers; in
            clean d && d.host.a.e == 4 && map (l: { k = l.source.kind; inherit (l) wins; }) ls
              == [ { k = "default"; wins = false; } { k = "nix"; wins = false; } { k = "file"; wins = true; } ]; }
        { name = "nix: a layer from Nix names its attribute";
          ok = let d = diag { host.use = [ "a" ]; spec.hosts.H.a.e = 4; }; w = lib.findFirst (l: l.wins) null d.detail.host.a.e.layers; in
            w.source.kind == "nix" && w.source.attr == "hosts.H.a.e" && w.source.line != null; }
        { name = "nix: a set value from Nix keeps the set's path and names the attribute";
          ok = let d = diag { host.use = [ "s" ]; sets.s.use = [ "a" ]; spec.sets.s.a.e = 6; }; w = lib.findFirst (l: l.wins) null d.detail.host.a.e.layers; in
            clean d && d.host.a.e == 6 && w.source.kind == "set" && w.source.set == "s" && w.source.attr == "sets.s.a.e" && w.source.via == [ "s" ]; }
        { name = "nix: a set only in Nix is a node"; ok = on (diag { host.use = [ "k" ]; spec.sets.k.use = [ "a" ]; }) == [ "a" ]; }
        { name = "nix: two sets, one per side, still conflict like two TOML sets";
          ok = only "conflict" (diag { host.use = [ "s1" "s2" "a" ]; sets.s1.a.e = 1; spec.sets.s2.a.e = 2; }); }
        { name = "nix: the own file in Nix decides a conflict between sets, as a deviation";
          ok = let d = diag { host.use = [ "s1" "s2" "a" ]; sets = { s1.a.e = 1; s2.a.e = 2; }; spec.hosts.H.a.e = 9; }; in clean d && d.host.a.e == 9; }
        { name = "nix: set descriptions that differ conflict";
          ok = only "source_conflict" (diag { sets.s.description = "one"; spec.sets.s.description = "two"; })
            && clean (diag { sets.s.description = "one"; spec.sets.s.description = "one"; }); }
        { name = "nix: an error in the Nix side names the attribute, not the TOML file";
          ok = let m = firstMessage (diag { spec.hosts.H.a.zzz = 1; }); in
            only "unknown" (diag { spec.hosts.H.a.zzz = 1; }) && lib.hasInfix "hosts.H" m && !(lib.hasInfix "host.toml" m); }
        { name = "nix: a scope error in Nix says which attribute the slot goes in";
          ok = let d = diag { spec.hosts.H.a.u = 1; }; in only "scope" d && lib.hasInfix "users.u" (firstMessage d); }
        { name = "nix: a bad Nix value does not reach the merged spec (one error, not two)";
          ok = codes (diag { host.use = [ "a" ]; spec.hosts.H = { a.e = "five"; use = [ "zzz" ]; }; }) == [ "type" "unknown" ]
            || codes (diag { host.use = [ "a" ]; spec.hosts.H = { a.e = "five"; use = [ "zzz" ]; }; }) == [ "unknown" "type" ]; }
        { name = "nix: users that are not a list, in Nix"; ok = only "type" (diag { spec.hosts.H.users = "u"; }); }
        { name = "nix: the spec's shape is checked";
          ok = only "shape" (diag { spec = { hostz = { }; }; }) && only "shape" (diag { spec.hosts.H = 3; })
            && only "shape" (diag { spec.users.u.on = 1; }) && only "shape" (diag { spec = 3; }); }
        { name = "nix: an empty spec changes nothing";
          ok = let x = diagSplit picks.toml fullSpec; y = C.diagnose { catalog = map declare fx; host = "H"; hostData = fullSpec.host;
            users.u = { data = fullSpec.user; dataOnHost = fullSpec.onHost; }; sets = fullSpec.sets; }; in
            fingerprint x == fingerprint y && x.detail.host == y.detail.host && x.detail.users.u.detail == y.detail.users.u.detail; }
      ];
    in
    tests ++ precedence ++ keysPrecedence ++ nixTests;

  # The fixture repo, end to end: files on disk → graph and modules.
  graph = C.graph [ "desktop" "laptop" ];
  dropGraph = (mkWith { root = ./repo-drop; } "en").graph [ "one" "two" ];
  # The same repo written only in Nix (nix-only/spec.nix), and the TOML repo with that
  # same spec in Nix too (merging a spec with itself changes nothing).
  nixOnly = mkWith { root = ./nix-only; spec = ./nix-only/spec.nix; } "en";
  nixGraph = nixOnly.graph [ "desktop" "laptop" ];
  twice = mkWith { spec = ./nix-only/spec.nix; } "en";
  twiceGraph = twice.graph [ "desktop" "laptop" ];
  # A graph without where things came from (a layer both sources give counts once; a
  # primitive's path is relative to `root`, which differs).
  noSources = g:
    let vals = lib.mapAttrs (_: lib.mapAttrs (_: r: r // { layers = lib.unique (map (l: removeAttrs l [ "source" ]) r.layers); })); in
    removeAttrs g [ "sources" "nix_spec" ] // {
      catalog = map (p: removeAttrs p [ "path" ]) g.catalog;
      hosts = lib.mapAttrs (_: h: removeAttrs h [ "spec_files" ] // {
        values = vals h.values;
        user_values = lib.mapAttrs (_: u: removeAttrs u [ "spec_files" ] // { values = vals u.values; }) h.user_values;
      }) g.hosts;
      sets = lib.mapAttrs (_: x: removeAttrs x [ "spec_files" ]) g.sets;
    };
  hmOpts = { options.tui = lib.mkOption { type = types.str; default = "off"; }; options.aliases = lib.mkOption { type = types.str; default = "off"; }; };
  nxOpts = [ { options.out = lib.mkOption { type = types.str; }; } { options.warnings = lib.mkOption { type = types.listOf types.str; default = [ ]; }; } ];
  nixRepoTests = [
    { name = "nix-only repo: the same graph as the TOML one, but for the sources"; ok = noSources nixGraph == noSources graph; }
    { name = "TOML repo plus the same spec in Nix: the same graph as TOML alone, but for the sources"; ok = noSources twiceGraph == noSources graph; }
    { name = "nix-only repo: the same modules";
      ok = (lib.evalModules { modules = [ (nixOnly.nixos "desktop") ] ++ nxOpts; }).config.out == "engine on, users: alice"
        && (lib.evalModules { modules = [ (nixOnly.home "desktop" "alice") hmOpts ]; }).config == (lib.evalModules { modules = [ (C.home "desktop" "alice") hmOpts ]; }).config; }
    { name = "graph: the sources in use"; ok = graph.sources == [ "toml" ] && nixGraph.sources == [ "nix" ] && twiceGraph.sources == [ "toml" "nix" ]; }
    { name = "graph: each host's spec files, per source";
      ok = nixGraph.hosts.desktop.spec_files == { toml = null; nix = "hosts.desktop"; }
        && graph.hosts.desktop.spec_files == { toml = "hosts/desktop/host.toml"; nix = null; }
        && twiceGraph.hosts.desktop.user_values.alice.spec_files == { user = { toml = "users/alice/user.toml"; nix = "users.alice"; }; "user@host" = { toml = null; nix = null; }; }
        && nixGraph.sets.studio.spec_files == { toml = null; nix = "sets.studio"; }; }
    { name = "graph: nix_spec lists what Nix gives each file, by its TOML path, with the file and line";
      ok = let x = nixGraph.nix_spec."sets/studio.toml"; in
        x.attr == "sets.studio" && x.path == "spec.nix" && builtins.isInt x.line && x.values == { engine.extra = [ "gimp" ]; }
        && nixGraph.nix_spec."hosts/desktop/host.toml".users == [ "alice" ] && graph.nix_spec == { }; }
    { name = "graph: a value from a Nix set says the attribute and the file";
      ok = let l = lib.last nixGraph.hosts.desktop.user_values.alice.values.engine.extra.layers; in
        l.source.kind == "set" && l.source.attr == "sets.studio.engine.extra" && l.source.path == "spec.nix" && l.source.set == "studio"; }
    { name = "graph: the same value in both sources gives two layers"; ok = lib.length twiceGraph.hosts.desktop.user_values.alice.values.engine.extra.layers == 3; }
    { name = "load: a host only in Nix needs no TOML file; one in neither says both";
      ok = (nixOnly.diagnose (nixOnly.load "desktop")).errors == [ ]
        && (let e = builtins.head (nixOnly.diagnose (nixOnly.load "nowhere")).errors; in e.code == "missing" && lib.hasInfix "hosts.nowhere" e.message); }
    { name = "load: the Nix spec may be inline, without a file";
      ok = let c = mkWith { root = ./nix-only; spec = { hosts.h.users = [ "bob" ]; users.bob.use = [ "tui" ]; }; } "en"; d = c.diagnose (c.load "h"); in
        d.errors == [ ] && lib.elem "tui" d.usersOn.bob; }
  ];
  # repo-roles: set watch has roles server and viewer (many); laptop takes both, desktop
  # is a viewer, media-box only uses the set.
  R = mkWith { root = ./repo-roles; primitives = [ ./repo-roles/modules/beacon ./repo-roles/modules/viewer ]; } "en";
  rolesGraph = R.graph [ "desktop" "laptop" "media-box" ];
  evalHost = h: (lib.evalModules { modules = [ (R.nixos h)
    { options.out = lib.mkOption { type = types.str; default = "off"; }; options.served = lib.mkOption { type = types.str; default = "off"; }; }
    { options.warnings = lib.mkOption { type = types.listOf types.str; default = [ ]; }; } ]; }).config;
  # Wave 1 together (roles × Nix spec × legacy). The watch set of repo-roles written in
  # Nix, for a repo whose hosts are only in Nix.
  watchNix = {
    use = [ "viewer" ];
    from.viewer = { server.role = "server"; port = { role = "server"; slot = "beacon.port"; }; };
    roles.server = { use = [ "beacon" ]; beacon.port = 7100; from.beacon.viewers.role = "viewer"; };
    roles.viewer.many = true;
  };
  rolePrims = [ ./repo-roles/modules/beacon ./repo-roles/modules/viewer ];
  # Hosts nas (the server) and tv (a viewer) exist only in the Nix spec.
  NO = mkWith { root = ./nix-only; primitives = rolePrims; spec = {
    hosts.nas = { users = [ ]; use = [ "watch" ]; take.watch = "server"; };
    hosts.tv = { users = [ ]; use = [ "watch" ]; take.watch = "viewer"; };
    sets.watch = watchNix;
  }; } "en";
  NO2 = mkWith { root = ./nix-only; primitives = rolePrims; spec = {
    hosts.tv = { users = [ ]; use = [ "watch" ]; take.watch = "viewer"; };
    sets.watch = watchNix // { description = "Watch, from Nix."; };
  }; } "en";
  # repo-roles, with desktop cutting the part of the role it takes (a take it does not hold).
  cutTake = mkWith { root = ./repo-roles; primitives = rolePrims;
    spec.hosts.desktop.off = [ "watch/viewer" ]; } "en";
  # repo-roles on disk, plus a host only in Nix that also takes the single role server.
  NR = extra: mkWith ({ root = ./repo-roles; primitives = rolePrims; } // extra) "en";
  nasToo = NR { spec.hosts.nas = { users = [ ]; use = [ "watch" ]; take.watch = "server"; }; };
  # repo-roles with desktop's legacy node from ../repo, used in the server role's part.
  RL = spec: mkWith { root = ./repo-roles; primitives = rolePrims ++ [ ./repo/hosts/desktop ]; inherit spec; } "en";
  codesOf = c: h: map (e: e.code) (c.diagnose (c.load h)).errors;
  wave1Tests = [
    { name = "roles × nix: a host only in the Nix spec holds a role, and the others read it";
      ok = let d = NO.diagnose (NO.load "tv"); in
        d.errors == [ ] && d.host.viewer.server == "nas" && d.host.viewer.port == 7100; }
    { name = "roles × nix: the holder gets its part (values and reads) from a Nix set";
      ok = let d = NO.diagnose (NO.load "nas"); in d.errors == [ ] && lib.elem "beacon" d.on && d.host.beacon.viewers == [ "tv" ]; }
    { name = "roles × nix: the graph lists Nix-only holders";
      ok = (NO.graph [ "tv" ]).roles == { watch = { server = [ "nas" ]; viewer = [ "tv" ]; }; }; }
    { name = "roles × nix: a read and a part value written in Nix say the attribute";
      ok = let
          g = NO.graph [ "nas" "tv" ];
          win = r: (lib.findFirst (x: x.wins) null r.layers).source;
          read = win g.hosts.tv.values.viewer.port;
          part = win g.hosts.nas.values.beacon.port;
        in read.kind == "role" && read.attr == "sets.watch.from.viewer.port" && builtins.isInt read.line && read.hosts == [ "nas" ]
          && part.kind == "set" && part.role == "server" && part.attr == "sets.watch.roles.server.beacon.port" && builtins.isInt part.line; }
    { name = "roles × nix: a Nix-only holder is seen by the TOML hosts (two holders of a single role)";
      ok = (nasToo.graph [ "media-box" ]).roles.watch.server == [ "laptop" "nas" ]
        && lib.elem "role_ambiguous" (codesOf nasToo "media-box") && lib.elem "role_ambiguous" (codesOf nasToo "nas"); }
    { name = "roles × nix: take joins by set; the same set taken differently is source_conflict";
      ok = codesOf (NR { spec.hosts.desktop.take.other = "x"; }) "desktop" == [ "unknown" ]
        && lib.elem "source_conflict" (codesOf (NR { spec.hosts.laptop.take.watch = "viewer"; }) "laptop")
        && codesOf (NR { spec.hosts.laptop.take.watch = [ "server" "viewer" ]; }) "laptop" == [ ]; }
    { name = "roles × nix: a role written in Nix joins the TOML set's roles part by part; one value both give differently is source_conflict";
      ok = let c = NR { spec.sets.watch.roles.extra.description = "x"; }; in
        (c.graph [ "laptop" ]).sets.watch.roles ? extra && codesOf c "laptop" == [ ]
        && lib.elem "source_conflict" (codesOf (NR { spec.sets.watch.roles.viewer.many = false; }) "laptop"); }
    { name = "roles × nix: a role part can be cut from the Nix spec";
      ok = let d = (NR { spec.hosts.laptop.off = [ "watch/server" ]; }).diagnose ((NR { spec.hosts.laptop.off = [ "watch/server" ]; }).load "laptop"); in
        !(lib.elem "beacon" d.on) && lib.any (e: e.code == "role_missing") d.errors; }
    { name = "legacy × nix: a legacy node used from the Nix spec mounts on its host";
      ok = let c = withLegacy { spec.hosts.desktop.use = [ "desktop-local" ]; }; d = c.diagnose (c.load "desktop"); in
        d.errors == [ ] && lib.elem "desktop-local" d.on; }
    { name = "legacy × nix: used from the Nix spec on another host is legacy_host";
      ok = lib.elem "legacy_host" (codesOf (withLegacy { spec.hosts.laptop.use = [ "desktop-local" ]; }) "laptop"); }
    { name = "legacy × roles: a legacy node in a role's part is allowed, and checked against its holders";
      ok = let
          c = RL { sets.watch.roles.server.use = [ "desktop-local" ]; };
          e = lib.findFirst (x: x.code == "legacy_host") null (c.diagnose (c.load "laptop")).errors;
        in e != null && e.file == "hosts/laptop/host.toml" && lib.hasInfix "watch/server" e.message
          && codesOf c "desktop" == [ ] && !(lib.elem "desktop-local" (c.diagnose (c.load "desktop")).on); }
    { name = "legacy × roles: on a holder in its legacyOf it mounts; cut, the error goes";
      ok = let
          c = RL { sets.watch.roles.server.use = [ "desktop-local" ]; hosts.laptop.off = [ "desktop-local" ]; };
          moved = RL { sets.watch.roles.viewer.use = [ "desktop-local" ]; hosts.laptop.off = [ "desktop-local" ]; hosts.media-box.off = [ "desktop-local" ]; };
          on = (c.diagnose (c.load "laptop")).on;
        in codesOf c "laptop" == [ ] && lib.elem "beacon" on && !(lib.elem "desktop-local" on) && codesOf moved "desktop" == [ ] && lib.elem "desktop-local" (moved.diagnose (moved.load "desktop")).on; }
  ];
  # repo-keys: maps merged key by key (merge = "keys"). desktop overrides one port of set
  # net; alice's palette gets keys from the default, set look, her user.toml, the Nix
  # spec (repo-keys/spec.nix) and, on desktop, her on/desktop.toml.
  K = mkWith { root = ./repo-keys; primitives = [ ./repo-keys/modules/palette ./repo-keys/modules/ports ]; spec = ./repo-keys/spec.nix; } "en";
  keysGraph = K.graph [ "desktop" "laptop" ];
  keysOpts = {
    nixos = [ { options.ports = lib.mkOption { type = types.attrsOf types.port; default = { }; }; } { options.warnings = lib.mkOption { type = types.listOf types.str; default = [ ]; }; } ];
    home = [ { options.palette = lib.mkOption { type = types.attrsOf types.str; default = { }; }; } ];
  };
  keysTests = [
    { name = "keys repo: every host compiles"; ok = lib.all (h: h.ok) (builtins.attrValues keysGraph.hosts); }
    { name = "keys repo: the host's own key over the set's, the set's other keys and the default's kept";
      ok = keysGraph.hosts.desktop.values.ports.open.value == { web = 80; db = 6000; cache = 6379; }; }
    { name = "keys repo: a user's map from every layer, user@host deciding its key on that machine only";
      ok = keysGraph.hosts.desktop.user_values.alice.values.palette.apps.value == { panel = "plain"; editor = "warm"; terminal = "night"; viewer = "soft"; }
        && keysGraph.hosts.laptop.user_values.alice.values.palette.apps.value == { panel = "plain"; editor = "warm"; terminal = "dark"; viewer = "soft"; }; }
    { name = "keys repo: the layers say which keys each decides, TOML and Nix of one file apart";
      ok = map (l: { k = l.source.kind; inherit (l) level keys wins; }) keysGraph.hosts.desktop.user_values.alice.values.palette.apps.layers == [
        { k = "default"; level = 0; keys = [ "panel" ]; wins = true; }
        { k = "set"; level = 1; keys = [ "editor" ]; wins = true; }
        { k = "nix"; level = 2; keys = [ "viewer" ]; wins = true; }
        { k = "file"; level = 2; keys = [ ]; wins = false; }
        { k = "file"; level = 3; keys = [ "terminal" ]; wins = true; } ]; }
    { name = "keys repo: deviations per key, on the host and the user";
      ok = keysGraph.hosts.desktop.deviations == [ { ref = "ports.open"; key = "db"; value = 6000; set = "net"; set_value = 5432; file = "hosts/desktop/host.toml"; } ]
        && keysGraph.hosts.desktop.user_values.alice.deviations == [ { ref = "palette.apps"; key = "terminal"; value = "night"; set = "look"; set_value = "warm"; file = "users/alice/on/desktop.toml"; } ]; }
    { name = "keys repo: the catalog says merge keys"; ok = lib.all (p: lib.all (s: s.merge == "keys") (builtins.attrValues p.slots)) keysGraph.catalog; }
    { name = "keys repo: the modules get the merged maps";
      ok = (lib.evalModules { modules = [ (K.nixos "desktop") ] ++ keysOpts.nixos; }).config.ports == { web = 80; db = 6000; cache = 6379; }
        && (lib.evalModules { modules = [ (K.home "laptop" "alice") ] ++ keysOpts.home; }).config.palette == { panel = "plain"; editor = "warm"; terminal = "dark"; viewer = "soft"; }; }
  ];
  # The graphs written to tests/fixtures (graphs.nix): stale fixtures fail here, so the
  # CLI tests and the JSON Schema check (tests/test_graph_schema.py) see real output.
  fixtureGraphs = (import ./graphs.nix { inherit lib; }).fixtures;
  fixtureFile = n: if n == "repo" then ../../../tests/fixtures/graph.json else ../../../tests/fixtures/graphs + "/${n}.json";
  fixtureTests = map (n: {
    name = "graph fixture ${n} is up to date (tools/make-graph-fixture.sh)";
    ok = builtins.pathExists (fixtureFile n)
      && builtins.fromJSON (builtins.readFile (fixtureFile n)) == builtins.fromJSON (builtins.toJSON fixtureGraphs.${n});
  }) (builtins.attrNames fixtureGraphs);
  repoTests = nixRepoTests ++ wave1Tests ++ keysTests ++ fixtureTests ++ [
    { name = "graph is JSON"; ok = (builtins.tryEval (builtins.toJSON graph)).success; }
    { name = "graph: schema, catalog, files"; ok = graph.schema == 2 && map (p: p.name) graph.catalog == [ "engine" "tui" ] && graph.files.host == "hosts/{host}/host.toml"; }
    { name = "graph: desktop compiles, with its sets"; ok = graph.hosts.desktop.ok && lib.sort (x: y: x < y) (map (s: s.name) graph.hosts.desktop.sets) == [ "base" "studio" ]; }
    { name = "graph: desktop's deep cut is on its edge"; ok = graph.hosts.desktop.cuts == [ { node = "tui/aliases"; via = [ "studio" "base" "tui" "tui/aliases" ]; file = "hosts/desktop/host.toml"; by = "hosts/desktop/host.toml"; } ]; }
    { name = "graph: desktop's user has the TUI but not its aliases";
      ok = lib.sort (x: y: x < y) graph.hosts.desktop.user_values.alice.active == [ "engine" "tui" ]; }
    { name = "graph: alice's set brings the engine to laptop, which lacks it"; ok = !graph.hosts.laptop.ok && map (e: e.code) graph.hosts.laptop.errors == [ "requirement" ]; }
    { name = "graph: union from a set"; ok = graph.hosts.desktop.user_values.alice.values.engine.extra.value == [ "gimp" ]; }
    { name = "graph: who uses each set, a user who brings it too though the host has it"; ok = map (x: x.host + ":" + toString x.user) graph.sets.studio.used_by == [ "desktop:" "desktop:alice" "laptop:alice" ]; }
    { name = "graph: a user's own sets and use, per file"; ok = let a = graph.hosts.desktop.user_values.alice; in
        lib.elem "studio" a.own_sets && lib.elem "base" a.own_sets && a.use_by_file == { user = [ "studio" ]; "user@host" = [ ]; }; }
    # A half may only ask for the inputs the instance passes (nix/compiler/default.nix).
    # Nix alone would say only that an attribute is missing, naming neither the list nor
    # flake.nix.
    { name = "inputs: a half needing an input the instance does not pass is a catalog error";
      ok = let c = mkWith { primitives = [ ./inputs/needsinput ]; } "en";
               es = c.validateCatalog c.catalog;
           in lib.any (e: e.code == "catalog" && lib.hasInfix "inputs.tool" e.message) es
              && !(lib.any (e: lib.hasInfix "inputs.maybe" e.message) es); }
    { name = "inputs: with the input passed, no error; the guarded one still needs nothing";
      ok = let c = mkWith { primitives = [ ./inputs/needsinput ]; inputs.tool = "x"; } "en";
           in c.validateCatalog c.catalog == [ ]; }
    { name = "inputs: `inputs.x or default` alone is not a requirement";
      ok = let c = mkWith { primitives = [ ./repo/modules/engine ]; } "en";
           in c.askedInputs "{ inputs, ... }: { a = inputs.one or 1; b = inputs.two; }" == [ "two" ]; }
    { name = "inputs: a name used both guarded and bare is still a requirement";
      ok = let c = mkWith { primitives = [ ./repo/modules/engine ]; } "en";
           in c.askedInputs "{ inputs, ... }: { a = inputs.one or 1; b = inputs.one; }" == [ "one" ]; }
    { name = "inputs: a mention in a comment or behind a dot is not a requirement";
      ok = let c = mkWith { primitives = [ ./repo/modules/engine ]; } "en";
           in c.askedInputs "# inputs.commented\n{ self, ... }: { a = self.inputs.nested; }" == [ ]; }
    { name = "graph: an unused set is suggested"; ok = lib.any (s: s.code == "unused_set" && s.set == "old") graph.suggestions; }
    # Disconnected nodes (DESIGN §18): in the catalog, in use nowhere. Disconnecting is not
    # deleting, so the point is to tell a decision from an oversight.
    { name = "disconnected: a node in use nowhere is listed, undeclared, and suggested";
      ok = let g = (legacyConf ./repo/pending-legacy.toml).graph [ "desktop" "laptop" ];
               d = lib.findFirst (x: x.name == "desktop-local") null g.disconnected;
           in d != null && d.kind == "legacy" && !d.declared && d.since == null
              && lib.any (x: x.code == "unused_node" && x.node == "desktop-local") g.suggestions; }
    { name = "disconnected: declaring it keeps it listed with its date and reason, and stops the suggestion";
      ok = let g = (legacyConf ./repo/disconnected.toml).graph [ "desktop" "laptop" ];
               d = lib.findFirst (x: x.name == "desktop-local") null g.disconnected;
           in d != null && d.declared && d.since == "2026-12-26"
              && d.why == "replaced by the new engine"
              && !(lib.any (x: x.code == "unused_node") g.suggestions); }
    { name = "disconnected: a note on a node that IS in use is stale_disconnected";
      ok = let g = (legacyConf ./repo/disconnected-stale.toml).graph [ "desktop" "laptop" ]; in
        lib.any (x: x.code == "stale_disconnected" && x.node == "engine") g.suggestions
        && !(lib.any (x: x.name == "engine") g.disconnected); }
    { name = "disconnected: a note on a name the catalog does not have is unknown_disconnected";
      ok = let g = (legacyConf ./repo/disconnected-unknown.toml).graph [ "desktop" "laptop" ]; in
        lib.any (x: x.code == "unknown_disconnected" && x.node == "nope") g.suggestions; }
    { name = "disconnected: a node active for a user only is not disconnected";
      ok = let g = graph; in !(lib.any (x: x.name == "engine" || x.name == "tui") g.disconnected); }
    { name = "graph: no drop suggestion when only one user of the set cuts"; ok = !(lib.any (s: s.code == "drop_member") graph.suggestions); }
    # repo-drop: hosts one and two use kit → studio → {engine, base → tui}; base cuts
    # tui/aliases itself, studio cuts engine itself, and both hosts cut engine in their own file.
    { name = "drop: every user of kit cuts engine in their own file: drop suggested";
      ok = lib.any (s: s.code == "drop_member" && s.set == "kit" && s.node == "engine") dropGraph.suggestions; }
    { name = "drop: a cut made by a set (base) is nobody's own cut: no suggestion for kit, studio or base";
      ok = !(lib.any (s: s.code == "drop_member" && s.node == "tui/aliases") dropGraph.suggestions); }
    { name = "drop: studio already cuts engine itself: nothing to drop from studio";
      ok = !(lib.any (s: s.code == "drop_member" && s.set == "studio") dropGraph.suggestions); }
    { name = "resolve throws for a host with errors"; ok = fails (C.resolve (C.load "laptop")) && !(fails (C.resolve (C.load "desktop"))); }
    { name = "messages come in the language asked, codes do not change";
      ok = let
        en = builtins.head (C.diagnose (C.load "laptop")).errors;
        es = builtins.head ((mk "es").diagnose ((mk "es").load "laptop")).errors;
      in lib.hasInfix "brings `engine`" en.message && lib.hasInfix "trae `engine`" es.message && en.code == es.code; }
    { name = "an unknown language falls back to English"; ok = builtins.head ((mk "xx").diagnose ((mk "xx").load "laptop")).errors == builtins.head (C.diagnose (C.load "laptop")).errors; }
    { name = "nixos module of a host that compiles";
      ok = (lib.evalModules { modules = [ (C.nixos "desktop") { options.out = lib.mkOption { type = types.str; }; } { options.warnings = lib.mkOption { type = types.listOf types.str; default = [ ]; }; } ]; }).config.out == "engine on, users: alice"; }
    { name = "home module: the TUI is mounted, its cut aliases are not";
      ok = let c = (lib.evalModules { modules = [ (C.home "desktop" "alice")
        { options.tui = lib.mkOption { type = types.str; default = "off"; }; options.aliases = lib.mkOption { type = types.str; default = "off"; }; } ]; }).config;
      in c.tui == "dark" && c.aliases == "off"; }
    { name = "home module of a user the host does not host"; ok = fails (C.home "desktop" "bob"); }
    { name = "leak: a primitive naming the host does not compile";
      ok = lib.elem "visibility" (map (e: e.code) (C.diagnose ((C.load "desktop") // { host = "engine"; })).errors); }
    { name = "leak: a comment naming the host is not a leak"; ok = C.leakCheck { file = "f"; text = "# runs on desktop\n{ }"; names = [ "desktop" ]; } == [ ]; }
    { name = "leak: a repo path with /home/ inside is not a leak"; ok = C.leakCheck { file = "f"; text = "{ x = ./modules/home/a.nix; y = \"dots/home/b\"; }"; names = [ ]; } == [ ]; }
    { name = "leak: an absolute /home/ path is"; ok = map (e: e.code) (C.leakCheck { file = "f"; text = "{ x = \"/home/alice/a\"; }"; names = [ ]; }) == [ "visibility" ]; }
    { name = "leak: code naming the host still is"; ok = map (e: e.code) (C.leakCheck { file = "f"; text = "{ x = \"desktop\"; } # fine"; names = [ "desktop" ]; }) == [ "visibility" ]; }
    { name = "nixos and home modules give the host's name as data";
      ok = let
        opt = { options.out = lib.mkOption { type = types.str; default = ""; }; options.warnings = lib.mkOption { type = types.listOf types.str; default = [ ]; }; };
        nx = (lib.evalModules { modules = [ (C.nixos "desktop") opt ]; }).config.t.host.name;
        hm = (lib.evalModules { modules = [ (C.home "desktop" "alice") { options.tui = lib.mkOption { type = types.str; }; options.aliases = lib.mkOption { type = types.str; default = ""; }; } ]; }).config.t.host.name;
      in nx == "desktop" && hm == "desktop"; }
    { name = "leak: names are whole words"; ok = !(lib.elem "visibility" (map (e: e.code) (C.diagnose ((C.load "desktop") // { host = "engin"; })).errors)); }
    { name = "conformance: everything classified, debt as recorded"; ok = confCodes ./repo/pending.toml == { errors = [ ]; warnings = 0; }; }
    { name = "conformance: debt counts code, not comments"; ok = C.debtOf (builtins.readFile ./repo/legacy/shell.nix) == 2; }
    { name = "conformance: debt ignores attribute paths"; ok = C.debtOf "x = config.services.foo.host; y = cfg.username;" == 0; }
    { name = "conformance: an unclassified file is an error"; ok = (confCodes ./repo/pending-missing.toml).errors == [ "conformance" ]; }
    { name = "conformance: debt going up is an error"; ok = (confCodes ./repo/pending-low.toml).errors == [ "conformance" ]; }
    { name = "conformance: debt going down warns to lower it"; ok = confCodes ./repo/pending-high.toml == { errors = [ ]; warnings = 1; }; }
    { name = "conformance: a stale entry is an error"; ok = (confCodes ./repo/pending-stale.toml).errors == [ "conformance" ]; }
    { name = "conformance: a kind that is not one is an error"; ok = (confCodes ./repo/pending-kind.toml).errors == [ "conformance" ]; }
    { name = "conformance: files of primitives need no entry, and the summary counts them";
      ok = ((withPending ./repo/pending.toml).graph [ "desktop" ]).conformance == { files = 7; in_primitives = 5; in_legacy = 0; pending = 2; pending_files = [
          { file = "legacy/glue.nix"; kind = "glue"; since = "2026-07-22"; }
          { file = "legacy/shell.nix"; kind = "program"; since = "2026-07-22"; }
        ]; debt = 2; by_kind = { glue = 1; program = 1; }; legacy = 0; legacy_debt = 0; }; }
    # --- legacy nodes in the fixture repo (DESIGN §12)
    { name = "legacy: a legacy node naming its host is not a leak, and desktop compiles with it";
      ok = let d = CL.diagnose ((CL.load "desktop") // { hostData = { users = [ "alice" ]; use = [ "studio" "desktop-local" ]; off = [ "tui/aliases" ]; }; }); in d.errors == [ ] && lib.elem "desktop-local" d.on; }
    { name = "legacy: laptop using desktop's legacy node is an error";
      ok = lib.elem "legacy_host" (map (e: e.code) (CL.diagnose ((CL.load "laptop") // { hostData = { users = [ "alice" ]; use = [ "desktop-local" ]; }; })).errors); }
    { name = "legacy: the graph's catalog entry lists its files, debt and hosts";
      ok = let e = lib.findFirst (p: p.name == "desktop-local") null (CL.graph [ "desktop" ]).catalog; in
        e.kind == "legacy" && e.level == "host" && e.legacy == { files = [ "hosts/desktop/config.nix" "hosts/desktop/extra.nix" ]; debt = 4; hosts = [ "desktop" ]; }; }
    { name = "legacy: other catalog entries gain no field"; ok = lib.all (p: !(p ? legacy)) graph.catalog; }
    { name = "legacy: debt is lines of code, comments and punctuation aside";
      ok = C.legacyDebtOf "# a comment\n{ ... }:\n{\n  x = 1; # set\n\n  y = [\n    ./a.nix\n  ];\n}\n" == 3; }
    { name = "legacy conformance: recorded, debt as recorded"; ok = legacyCodes ./repo/pending-legacy.toml == { errors = [ ]; warnings = 0; }; }
    { name = "legacy conformance: the summary counts legacy nodes and their debt";
      ok = ((legacyConf ./repo/pending-legacy.toml).graph [ "desktop" ]).conformance
        == { files = 7; in_primitives = 5; in_legacy = 0; pending = 2; pending_files = [
          { file = "legacy/glue.nix"; kind = "glue"; since = "2026-07-22"; }
          { file = "legacy/shell.nix"; kind = "program"; since = "2026-07-22"; }
        ]; debt = 2; by_kind = { glue = 1; program = 1; }; legacy = 1; legacy_debt = 4; }; }
    { name = "conformance: a pending entry without `since` is an error (the clock P4 adds)";
      ok = let c = withPending ./repo/pending-nodate.toml;
               es = (c.graph [ "desktop" ]).hosts.desktop.errors ++ (c.diagnose (c.load "desktop")).errors;
           in lib.any (e: lib.hasInfix "since" (e.message or "")) es; }
    { name = "legacy conformance: an unrecorded legacy node is an error"; ok = (legacyCodes ./repo/pending.toml).errors == [ "conformance" ]; }
    { name = "legacy conformance: its debt going up is an error"; ok = (legacyCodes ./repo/pending-legacy-low.toml).errors == [ "conformance" ]; }
    { name = "legacy conformance: its debt going down warns to lower it"; ok = legacyCodes ./repo/pending-legacy-high.toml == { errors = [ ]; warnings = 1; }; }
    { name = "legacy conformance: a stale [legacy] entry is an error"; ok = (legacyCodes ./repo/pending-legacy-stale.toml).errors == [ "conformance" ]; }
    { name = "legacy conformance: legacy files under the modules need no pending entry";
      ok = let c = withLegacy { conformance = { modules = [ ./repo/modules ./repo/legacy ./repo/hosts ]; pending = ./repo/pending-legacy.toml; }; };
               s = (c.graph [ "desktop" ]).conformance; in
        s.in_legacy == 3 && s.pending == 2 && (c.diagnose (c.load "desktop")).errors == [ ]; }
    { name = "roles: graph is JSON, every host compiles"; ok = (builtins.tryEval (builtins.toJSON rolesGraph)).success && lib.all (h: h.ok) (builtins.attrValues rolesGraph.hosts); }
    { name = "roles: who holds each role, over the hosts on disk"; ok = rolesGraph.roles == { watch = { server = [ "laptop" ]; viewer = [ "desktop" "laptop" ]; }; }; }
    { name = "roles: each host lists the roles it holds";
      ok = rolesGraph.hosts.laptop.roles == [ { set = "watch"; role = "server"; } { set = "watch"; role = "viewer"; } ] && rolesGraph.hosts.media-box.roles == [ ]; }
    { name = "roles: the set lists its roles and what reads them";
      ok = let w = rolesGraph.sets.watch; in w.from.viewer.port == { role = "server"; slot = "beacon.port"; } && w.roles.server.use == [ "beacon" ]
        && w.roles.viewer.many && w.roles.server.from.beacon.viewers == { role = "viewer"; slot = null; }; }
    { name = "roles: the values read, with a role source"; ok = let v = rolesGraph.hosts.media-box.values.viewer; in
        v.server.value == "laptop" && v.port.value == 9000 && (lib.findFirst (x: x.wins) null v.port.layers).source.kind == "role"; }
    { name = "roles: the part is in the tree with kind role"; ok = lib.any (n: n.name == "watch/server" && n.kind == "role") rolesGraph.hosts.laptop.tree; }
    { name = "roles: each host's take as written, a string read as one role";
      ok = rolesGraph.hosts.laptop.take == { watch = [ "server" "viewer" ]; } && rolesGraph.hosts.desktop.take == { watch = [ "viewer" ]; }
        && rolesGraph.hosts.media-box.take == { }; }
    { name = "roles: a take the host does not hold is in take, not in roles (its part is cut)";
      ok = let d = cutTake.diagnose (cutTake.load "desktop"); g = cutTake.graph [ "desktop" ]; in
        g.hosts.desktop.take == { watch = [ "viewer" ]; } && g.hosts.desktop.roles == [ ] && d.warnings != [ ]; }
    { name = "roles × nix: nix_spec has a host's take and a set's description, when Nix gives them";
      ok = let g = NO.graph [ "nas" "tv" ]; in
        g.nix_spec."hosts/nas/host.toml".take == { watch = [ "server" ]; } && g.hosts.nas.take == { watch = [ "server" ]; }
        && !(g.nix_spec."sets/watch.toml" ? description)
        && (NO2.graph [ "tv" ]).nix_spec."sets/watch.toml".description == "Watch, from Nix."; }
    { name = "roles: NixOS modules get the values (no recursion between hosts)";
      ok = (evalHost "media-box").out == "laptop:9000" && (evalHost "desktop").out == "laptop:9000"
        && (evalHost "laptop").served == "port 9000 for desktop,laptop" && (evalHost "desktop").served == "off"; }
    { name = "roles: the fixture repo's graph has no roles, but gains the fields"; ok = graph.roles == { } && graph.hosts.desktop.roles == [ ] && graph.sets.studio.roles == { }; }
    { name = "a missing host file is a load error, not a crash"; ok = (builtins.head (C.diagnose (C.load "nowhere")).errors).code == "missing"; }
  ];
  fails = x: !(builtins.tryEval (builtins.deepSeq x x)).success;

  languages = [ "en" "es" ];
  all = lib.concatMap (l: map (x: x // { name = "[${l}] ${x.name}"; }) (suite (mk l))) languages ++ repoTests;
in
map (x: x.name) (lib.filter (x: !x.ok) all)
