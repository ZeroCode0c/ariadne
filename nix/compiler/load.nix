# Reading a host's spec, its users' and the sets from disk under `root`.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, root, ... }:
let
  inherit (builtins) concatMap;
  inherit (self) M fileOf err nameList catalog setsDir setData load;
in
{
  # Reads the spec of a host, of the users it hosts and the sets. What is missing does
  # not throw: it goes to `loadErrors`, so the graph shows it too.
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
      hostData = if hasHost then read hostFile else { users = [ ]; };
      userNames = nameList (hostData.users or null);
      fileU = u: fileOf { inherit host; user = u; } "user";
      fileUH = u: fileOf { inherit host; user = u; } "user@host";
    in {
      inherit catalog host hostData;
      sets = setData;
      users = lib.genAttrs userNames (u: {
        data = if exists (fileU u) then read (fileU u) else { };
        dataOnHost = if exists (fileUH u) then read (fileUH u) else { };
      });
      loadErrors =
        lib.optional (!hasHost) (err "missing" hostFile (M "compiler.no_host_file" { file = hostFile; }))
        ++ concatMap (u: lib.optional (!(exists (fileU u)))
          (err "missing" hostFile (M "compiler.no_user_file" { file = hostFile; user = u; missing = fileU u; }))) userNames;
    };
}
