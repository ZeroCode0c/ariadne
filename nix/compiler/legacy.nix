# Legacy nodes (DESIGN §12, SPEC §2.2): an existing module (a whole configuration.nix,
# or what is left of a host) enters the graph as one node of kind `legacy`, mounted
# as-is, per machine on purpose (`legacyOf`), cuttable, and counted as debt.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, ... }:
let
  inherit (builtins) attrNames concatMap elem filter isList isPath isString length;
  inherit (self) M err names relative codeOf isLegacy legacyHalves legacyPaths legacyFiles
    legacyDebtOf legacyDebt legacyShape legacyEntry legacyErrors;
in
{
  isLegacy = p: (p.kind or null) == "legacy";
  # The modules it mounts: its directory's nixos.nix / home.nix, or the `nixos` / `home`
  # paths its declaration gives (an existing module anywhere in the repository).
  legacyHalves = p: lib.optional (p ? nixos) p.nixos ++ lib.optional (p ? home) p.home;
  # What the node is made of: its halves and the other .nix files of its directory
  # (what the halves import), never its declaration. Relative to the root, sorted.
  legacyPaths = p: lib.unique (filter (f: isPath f && builtins.pathExists f) (legacyHalves p ++ (p.legacySources or [ ])));
  legacyFiles = p: lib.sort (a: b: a < b) (map relative (legacyPaths p));
  # Debt of a legacy file: its lines of code (comments and lines without a word aside:
  # `{`, `];`, `{ ... }:`). Carving a primitive out of it lowers it; zero means empty.
  legacyDebtOf = text:
    length (filter (l: builtins.match ".*[A-Za-z0-9_].*" l != null) (lib.splitString "\n" (codeOf text)));
  legacyDebt = p: lib.foldl' (a: f: a + legacyDebtOf (builtins.readFile f)) 0 (legacyPaths p);

  # Its shape, checked with the catalog: no slots, no owned nodes, at least one half
  # that is an existing file, and `legacyOf` (only on legacy nodes).
  legacyShape = p:
    let
      where = p.path or p.name or "?";
      e = msg: err "legacy_shape" where msg;
      halfKeys = filter (k: p ? ${k}) [ "nixos" "home" ];
      badHalf = k: !(isPath p.${k}) || !(builtins.pathExists p.${k});
      hosts = p.legacyOf or null;
    in
    if !(isLegacy p) then
      lib.optional (p ? legacyOf) (e (M "compiler.legacy.not_legacy" { inherit where; key = "legacyOf"; kind = toString (p.kindWord or "-"); }))
    else
      lib.optional ((p.slots or { }) != { }) (e (M "compiler.legacy.has_slots" { inherit where; slots = names (attrNames p.slots); }))
      ++ lib.optional ((p.owns or { }) != { }) (e (M "compiler.legacy.has_owns" { inherit where; owns = names (attrNames p.owns); }))
      ++ lib.optional (halfKeys == [ ]) (e (M "compiler.legacy.no_halves" { inherit where; }))
      ++ map (k: e (M "compiler.legacy.bad_half" { inherit where; key = k; value = toString p.${k}; })) (filter badHalf halfKeys)
      ++ lib.optional (!(isList hosts && hosts != [ ] && lib.all isString hosts))
        (e (M "compiler.legacy.no_hosts" { inherit where; key = "legacyOf"; }));

  # What the graph says of a legacy node (catalog entry `legacy`).
  legacyEntry = p: { files = legacyFiles p; debt = legacyDebt p; hosts = p.legacyOf or [ ]; };

  # A legacy node on in a host not in its `legacyOf` (for the host or any of its users)
  # is an error in the file whose `use` brought it.
  legacyErrors = { prims, host, hostFile, hostOn, hostReached, perUser }:
    let
      users = attrNames perUser;
      onFor = n: hostOn n || lib.any (u: perUser.${u}.on n) users;
      broughtIn = n:
        if hostReached ? ${n} then hostReached.${n}
        else lib.findFirst (r: r != null) { file = hostFile; via = [ n ]; }
          (map (u: if perUser.${u}.on n then perUser.${u}.reached.${n} or null else null) users);
      wrong = filter (p: isLegacy p && onFor p.name && isList (p.legacyOf or null) && !(elem host p.legacyOf)) prims;
    in
    map (p:
      let r = broughtIn p.name; in
      err "legacy_host" r.file (M "compiler.legacy.wrong_host" {
        file = r.file; node = p.name; inherit host; path = lib.concatStringsSep " → " r.via;
        hosts = names p.legacyOf; key = "legacyOf"; where = if p ? path then "${p.path}/default.nix" else p.name;
      })
    ) wrong;
}
