# Reading a host's spec, its users' and the sets from disk under `root`.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, root, ... }:
let
  inherit (builtins) concatMap;
  inherit (self) M fileOf err nameList catalog setsDir setData load nixSpec specTree;
in
{
  # Reads the spec of a host, of the users it hosts and the sets. What is missing does
  # not throw: it goes to `loadErrors`, so the graph shows it too. The Nix spec goes
  # along as `spec` (diagnose merges it); a file it defines need not exist in TOML.
  setsDir = dirOf (fileOf { set = "x"; } "set");
  setData =
    let dir = root + "/${setsDir}"; in
    if builtins.pathExists dir then
      lib.mapAttrs' (f: _: lib.nameValuePair (lib.removeSuffix ".toml" f) (lib.importTOML (dir + "/${f}")))
        (lib.filterAttrs (f: t: t == "regular" && lib.hasSuffix ".toml" f) (builtins.readDir dir))
    else { };
  load = host:
    let
      exists = rel: builtins.pathExists (root + "/${rel}");
      read = rel: lib.importTOML (root + "/${rel}");
      hostFile = fileOf { inherit host; } "host";
      hasHost = exists hostFile;
      tree = specTree nixSpec;
      inNix = tree.hosts ? ${host};
      hostData = if hasHost then read hostFile else if inNix then { } else { users = [ ]; };
      userNames = lib.unique (nameList (hostData.users or null) ++ nameList (tree.hosts.${host}.users or null));
      userInNix = u: tree.users ? ${u};
      fileU = u: fileOf { inherit host; user = u; } "user";
      fileUH = u: fileOf { inherit host; user = u; } "user@host";
    in {
      inherit catalog host hostData;
      spec = nixSpec;
      sets = setData;
      users = lib.genAttrs userNames (u: {
        data = if exists (fileU u) then read (fileU u) else { };
        dataOnHost = if exists (fileUH u) then read (fileUH u) else { };
      });
      loadErrors =
        lib.optional (!hasHost && !inNix) (err "missing" hostFile (if nixSpec == null
          then M "compiler.no_host_file" { file = hostFile; }
          else M "compiler.nix.no_host_file" { file = hostFile; attr = "hosts.${host}"; }))
        ++ concatMap (u: lib.optional (!(exists (fileU u)) && !(userInNix u))
          (err "missing" hostFile (if nixSpec == null
            then M "compiler.no_user_file" { file = hostFile; user = u; missing = fileU u; }
            else M "compiler.nix.no_user_file" { file = hostFile; user = u; missing = fileU u; attr = "users.${u}"; }))) userNames;
    };
}
