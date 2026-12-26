# Primitives: loading and normalizing declarations, the name analysis of their code, and the catalog's own checks.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, primitives, inputs, ... }:
let
  inherit (builtins) attrNames concatMap elem filter head isList length;
  inherit (self) scopes kinds ownedKinds merges mapTypes reserved M err names relative checkWord
    normalizeSlot halvesOf levelOf normalizePrimitive nixFiles loadPrimitive catalog
    mentions codeOf hardHome leakCheck leaks validateCatalog isLegacy legacyHalves legacyShape
    askedInputs unknownInputs;
in
{
  # Declarations. Unknown scope, kind or merge become null (keeping what was written).
  checkWord = valid: w: if elem w valid then w else null;
  normalizeSlot = s:
    s // {
      scopeWord = s.scope or null;
      scope = checkWord scopes (s.scope or null);
      mergeWord = s.merge or "single";
      merge = checkWord merges (s.merge or "single");
    };
  halvesOf = dir:
    let n = dir + "/nixos.nix"; h = dir + "/home.nix"; in
    lib.optionalAttrs (builtins.pathExists n) { nixos = n; }
    // lib.optionalAttrs (builtins.pathExists h) { home = h; };
  # Where a node can be on: with a system half, per host; otherwise per user.
  levelOf = x: if x ? nixos then "host" else if x ? home then "user" else "host";
  normalizePrimitive = p:
    let base = p // { kindWord = p.kind or null; kind = checkWord kinds (p.kind or null); }; in
    base // {
      slots = lib.mapAttrs (_: normalizeSlot) (p.slots or { });
      needs = p.needs or [ ];
      level = levelOf p;
      owns = lib.mapAttrs (o: d: d // {
        kindWord = d.kind or null;
        kind = checkWord ownedKinds (d.kind or null);
        id = "${p.name or "?"}/${o}";
        origin = p.name or "?";
        level = levelOf d;
      }) (p.owns or { });
    };

  nixFiles = dir: filter (f: lib.hasSuffix ".nix" (toString f)) (lib.filesystem.listFilesRecursive dir);

  loadPrimitive = dir:
    let
      raw = import dir { inherit lib; };
      withHalves = raw // halvesOf dir // {
        owns = lib.mapAttrs (o: d: d // halvesOf (dir + "/${o}")) (raw.owns or { });
      };
    in
    normalizePrimitive withHalves // { path = relative dir; sources = lib.unique (nixFiles dir ++ lib.optionals (isLegacy raw) (filter builtins.isPath (legacyHalves withHalves))); }
    # A legacy node is made of its halves and its directory's other files, not its declaration.
    // lib.optionalAttrs (isLegacy raw) { legacySources = filter (f: f != dir + "/default.nix") (nixFiles dir); };

  catalog = map loadPrimitive primitives;

  # Analysis: a primitive's code must not name a host or a user, nor hard-code a home.
  # Names are matched as whole words (`laptop` does not match `laptop2`).
  mentions = text: n: length (builtins.split "(^|[^A-Za-z0-9_])${lib.escapeRegex n}([^A-Za-z0-9_]|$)" text) > 1;
  # Code without `#` comments (a `#` inside a string cuts the rest of that line: harmless here).
  codeOf = text: lib.concatMapStringsSep "\n" (l: head (lib.splitString "#" l)) (lib.splitString "\n" text);
  # `/home/` starting a path, not inside one (`modules/home/x` is a repo path).
  hardHome = text: length (builtins.split "(^|[^A-Za-z0-9_.-])/home/" text) > 1;
  leakCheck = { file, text, names }:
    let code = codeOf text; in
    map (n: err "visibility" file (M "compiler.leak_name" { inherit file; name = n; })) (filter (mentions code) names)
    ++ lib.optional (hardHome code) (err "visibility" file (M "compiler.leak_home" { inherit file; }));
  # Which flake inputs a file's code *needs*: a literal `inputs.<name>` that is not guarded
  # by `or`. `inputs.tool or "none"` is defensive on purpose and valid when the instance
  # passes nothing, so it does not count; a name accessed both ways does. Not
  # `self.inputs.x` (the character before `inputs` may not be a dot) and not a mention in a
  # comment (`codeOf` drops those). Deliberately conservative: it only sees literal
  # accesses, so one built from a variable is invisible — a missed one leaves things as
  # they were, while a false one would block a valid evaluation.
  askedInputs = text:
    let
      code = codeOf text;
      countOf = re: length (filter isList (builtins.split re code));
      named = n: "(^|[^A-Za-z0-9_.])inputs\\.${lib.escapeRegex n}";
      all = lib.unique (map (m: lib.elemAt m 1)
        (filter isList (builtins.split "(^|[^A-Za-z0-9_.])inputs\\.([A-Za-z_][A-Za-z0-9_-]*)" code)));
      uses = n: countOf (named n + "([^A-Za-z0-9_-]|$)");
      guarded = n: countOf (named n + "[[:space:]]+or([^A-Za-z0-9_]|$)");
    in
    filter (n: uses n > guarded n) all;
  # A half only ever sees the inputs the instance chose (`nix/compiler/default.nix`,
  # `inputs`; `modules.nix` filters the rest out). Asking for one that is not there fails
  # with a bare missing-attribute error that names neither the list nor flake.nix, so the
  # compiler names both.
  unknownInputs = cat: concatMap (p:
    concatMap (f:
      let file = relative f; in
      map (n: err "catalog" file (M "compiler.unknown_input" {
            inherit file; input = n; known = names (attrNames inputs);
          }))
        (filter (n: !(inputs ? ${n})) (askedInputs (builtins.readFile f)))
    ) (filter builtins.isPath (p.sources or [ ]))
  ) cat;

  # Legacy nodes are per machine on purpose (`legacyOf`): their files are debt, not leaks.
  leaks = { catalog, host, users }: concatMap (p:
    concatMap (f: leakCheck { file = relative f; text = builtins.readFile f; names = [ host ] ++ users; }) (p.sources or [ ])
  ) (filter (p: !(isLegacy p)) catalog);

  # The catalog is checked too, so a badly declared primitive does not compile even
  # before anyone uses it.
  validateCatalog = cat:
    let
      allNames = map (p: p.name or "?") cat;
      repeated = lib.unique (filter (n: length (filter (m: m == n) allNames) > 1) allNames);
      ofPrimitive = p:
        let
          where = p.path or p.name or "?";
          e = err "catalog" where;
          ofSlot = h: s:
            let hasType = s ? type && s.type ? check; in
            lib.optional (s.scope == null)
              (e (M "compiler.bad_scope" { inherit where; slot = h; scope = toString (s.scopeWord or "-"); valid = names scopes; }))
            ++ lib.optional (!hasType)
              (e (M "compiler.no_type" { inherit where; slot = h; }))
            ++ lib.optional (s ? default && hasType && !(s.type.check s.default))
              (e (M "compiler.bad_default" { inherit where; slot = h; type = s.type.description; }))
            ++ lib.optional (s.merge == null)
              (e (M "compiler.bad_merge" { inherit where; slot = h; merge = toString s.mergeWord; valid = names merges; }))
            ++ lib.optional (s.merge == "union" && hasType && s.type.name != "listOf")
              (e (M "compiler.union_not_list" { inherit where; slot = h; }))
            ++ lib.optional (s.merge == "keys" && hasType && !(elem s.type.name mapTypes))
              (e (M "compiler.keys_not_map" { inherit where; slot = h; }));
          ofOwned = o: d:
            lib.optional (d.kind == null)
              (e (M "compiler.bad_owned_kind" { inherit where; node = d.id; kind = toString (d.kindWord or "-"); valid = names ownedKinds; }))
            ++ lib.optional (d ? nixos && p.level == "user")
              (e (M "compiler.owned_level" { inherit where; node = d.id; }));
        in
        lib.optional (!(p ? name)) (e (M "compiler.no_name" { inherit where; key = "name"; }))
        ++ lib.optional (elem (p.name or null) reserved)
          (e (M "compiler.reserved_name" { inherit where; name = p.name; reserved = names reserved; }))
        ++ lib.optional (lib.hasInfix "/" (p.name or ""))
          (e (M "compiler.slash_name" { inherit where; name = p.name; }))
        ++ lib.optional (p.kind == null)
          (e (M "compiler.bad_kind" { inherit where; kind = toString (p.kindWord or "-"); valid = names kinds; }))
        ++ map (n: e (M "compiler.unknown_need" { inherit where; name = n; known = names allNames; }))
          (filter (n: !(elem n allNames)) p.needs)
        ++ concatMap (h: ofSlot h p.slots.${h}) (attrNames p.slots)
        ++ concatMap (o: ofOwned o p.owns.${o}) (attrNames p.owns)
        ++ legacyShape p;
    in
    map (n: err "catalog" "<catalog>" (M "compiler.duplicate" { name = n; })) repeated
    ++ concatMap ofPrimitive cat
    ++ unknownInputs cat;
}
