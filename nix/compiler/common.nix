# The vocabulary (file kinds, scopes, kinds, merges, reserved names), messages and small helpers.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, root, language, ... }:
let
  inherit (builtins) attrNames attrValues concatStringsSep isAttrs isInt isList isString toJSON;
  inherit (self) files scopes kinds ownedKinds merges reserved catalogs readCatalog english
    local show M fileKinds fileOf setFile fileKindOf err warn format names arrow relative
    isNameList isUnion isKeys mapTypes nameList;
in
{
  # One vocabulary, on purpose: spec files and declarations always use these names.
  # Only the messages are translated (`language`).
  files = {
    host = "hosts/{host}/host.toml";
    user = "users/{user}/user.toml";
    "user@host" = "users/{user}/on/{host}.toml";
    set = "sets/{set}.toml";
  };
  scopes = [ "host" "user" "user@host" ];
  kinds = [ "fact" "policy" "package" "program" "service" "setting" ]
    ++ [ "legacy" ]; # an existing module as one node (legacy.nix)
  ownedKinds = [ "fragment" "effect" ];
  # single: the nearest layer decides the value; union (lists): every layer adds its
  # items; keys (attribute sets): every layer adds its keys, the nearest decides each key.
  merges = [ "single" "union" "keys" ];
  # The types `keys` merges: attribute sets (`attrsOf …`, `lazyAttrsOf …`, `attrs`).
  mapTypes = [ "attrsOf" "lazyAttrsOf" "attrs" ];
  # Frame keys of the files and the namespace's own options: no node may be called like them.
  reserved = [ "users" "use" "off" "description" "host" "on" ]
    ++ [ "take" "roles" "from" ]; # T4: roles between machines (roles.nix)

  # Messages: the CLI's catalogs, ariadne/i18n/<lang>/compiler.json and any
  # compiler-<area>.json beside it (one file per area, so areas can grow apart).
  catalogs = ../../ariadne/i18n;
  readCatalog = code:
    let
      dir = catalogs + "/${code}";
      own = f: t: t == "regular" && (f == "compiler.json" || (lib.hasPrefix "compiler-" f && lib.hasSuffix ".json" f));
      found = if builtins.pathExists dir then lib.attrNames (lib.filterAttrs own (builtins.readDir dir)) else [ ];
    in
    lib.foldl' (acc: f: acc // removeAttrs (builtins.fromJSON (builtins.readFile (dir + "/${f}"))) [ "_meta" ]) { } found;
  english = readCatalog "en";
  local = readCatalog language;
  show = v: if isString v then v else if isInt v then toString v else toJSON v;
  M = key: args:
    let
      raw = local.${key} or english.${key} or key;
      form = if isAttrs raw then (if (args.n or null) == 1 then raw.one else raw.other) else raw;
    in
    builtins.replaceStrings (map (k: "{${k}}") (attrNames args)) (map show (attrValues args)) form;

  # Which slot scopes each kind of file accepts, its frame keys and its level
  # (default 0 < sets 1 < host / user file 2 < user@host file 3).
  fileKinds = {
    host = { accepts = [ "host" ]; frame = [ "users" "use" "off" ] ++ [ "take" ]; level = 2; };
    user = { accepts = [ "user" ]; frame = [ "use" "off" ]; level = 2; };
    "user@host" = { accepts = [ "user" "user@host" ]; frame = [ "use" "off" ]; level = 3; };
    set = { accepts = scopes; frame = [ "use" "off" "description" ] ++ [ "roles" "from" ]; level = 1; };
  };
  fileOf = { host ? "<host>", user ? "<user>", set ? "<set>" }: kind:
    builtins.replaceStrings [ "{host}" "{user}" "{set}" ] [ host user set ] files.${kind};
  setFile = s: fileOf { set = s; } "set";
  fileKindOf = scope: { host = "host"; user = "user"; "user@host" = "user@host"; }.${scope};

  err = code: file: message: { inherit code file message; };
  warn = file: message: { inherit file message; };
  format = e: "error[${M "compiler.code.${e.code}" { }}]: ${e.message}";
  names = xs: if xs == [ ] then "-" else lib.concatMapStringsSep ", " (x: "`${x}`") xs;
  arrow = concatStringsSep " → ";
  relative = path: lib.removePrefix (toString root + "/") (toString path);
  isNameList = v: isList v && lib.all isString v;
  isUnion = s: s.merge == "union";
  isKeys = s: s.merge == "keys";
  nameList = v: if isNameList v then v else [ ];
}
