# Implementation: halves mounted without the host's identity, read-only options, and the NixOS / Home Manager modules.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, namespace, inputs, ... }:
let
  inherit (lib) types mkOption;
  inherit (builtins) attrNames attrValues concatMap elem filter head isFunction;
  inherit (self) M fileOf err format names relative catalog allowed wrap option optionsOf
    halvesIn onList hostName nixosModule homeModule;
in
{
  # Implementation: mounts a half without what identifies the host or the user, and
  # only if its node is on.
  # What a half may ask for: the module system's own arguments and the instance's `inputs`.
  # Everything else (host, username, osConfig, specialArgs, other specialArgs…) is refused.
  allowed = [ "config" "options" "lib" "pkgs" "modulesPath" "utils" "inputs" ];

  # A legacy half (an existing module, DESIGN §12) is mounted as it is: whatever
  # arguments it asks for and whatever it returns, imported only when its node is on.
  wrap = { path, on, legacy ? false }:
    if legacy then { imports = lib.optional on path; } else
    let
      f = import path;
      where = relative path;
      asked = if isFunction f then builtins.functionArgs f else { };
      bad = filter (a: !(elem a allowed)) (attrNames asked);
    in
    if !(isFunction f) then
      throw (format (err "shape" where (M "compiler.half_not_function" { file = where; })))
    else if bad != [ ] then
      throw (format (err "visibility" where (M "compiler.half_asks" { file = where; arg = head bad; })))
    else
      lib.setDefaultModuleLocation path (lib.setFunctionArgs
        (args:
          let
            r = f (lib.filterAttrs (n: _: elem n allowed) args // { inherit inputs; });
            extra = filter (k: elem k [ "options" "imports" "config" ]) (attrNames r);
          in
          if extra != [ ] then
            throw (format (err "shape" where (M "compiler.half_returns" { file = where; key = head extra; })))
          else { config = lib.mkIf on r; })
        (removeAttrs asked [ "inputs" ]));

  option = s: mkOption { type = s.type; readOnly = true; description = s.description or ""; };
  optionsOf = cat: keep: lib.listToAttrs (map (p:
    lib.nameValuePair p.name (lib.mapAttrs (_: option) (lib.filterAttrs (_: s: keep s.scope) p.slots))
  ) cat);
  # Every half of the catalog, with its node: primitives and the nodes they own.
  halvesIn = cat: half: concatMap (p:
    lib.optional (p ? ${half}) { node = p.name; path = p.${half}; legacy = (p.kind or null) == "legacy"; }
    ++ concatMap (o: lib.optional (o ? ${half}) { node = o.id; path = o.${half}; legacy = false; }) (attrValues p.owns)
  ) cat;
  onList = mkOption { type = types.listOf types.str; readOnly = true; description = "Nodes that are on here."; };

  # NixOS module from a resolved spec.
  hostName = mkOption { type = types.nullOr types.str; readOnly = true; description = "This host's name, as data (never to branch on: that is a slot)."; };
  nixosModule = { catalog, resolved, host ? null }: {
    _file = "ariadne/nix/compiler";
    imports = map (x: wrap { inherit (x) path legacy; on = elem x.node resolved.on; }) (halvesIn catalog "nixos");
    options.${namespace} = optionsOf catalog (sc: sc == "host") // {
      host.users = mkOption { type = types.listOf types.str; readOnly = true; description = "Users this host hosts."; };
      host.name = hostName;
      on = onList;
      users = mkOption {
        type = types.attrsOf (types.submodule { options = optionsOf catalog (sc: sc != "host") // { on = onList; }; });
        readOnly = true;
        description = "User-scope values of each hosted user, resolved for this host.";
      };
    };
    config = {
      ${namespace} = resolved.host // {
        host.users = attrNames resolved.users;
        host.name = host;
        on = resolved.on;
        users = lib.mapAttrs (u: v: v // { on = resolved.usersOn.${u}; }) resolved.users;
      };
      warnings = map (w: w.message) resolved.warnings;
    };
  };

  # Home Manager module: the host-scope values (read only), its own, and its nodes.
  homeModule = { catalog, resolved, host, user }:
    if !(resolved.users ? ${user}) then
      let file = fileOf { inherit host; } "host"; in
      throw (format (err "hosting" file (M "compiler.not_hosted" { inherit file user; key = "users"; users = names (attrNames resolved.users); })))
    else {
      _file = "ariadne/nix/compiler";
      imports = map (x: wrap { inherit (x) path legacy; on = elem x.node resolved.usersOn.${user}; }) (halvesIn catalog "home");
      options.${namespace} = optionsOf catalog (_: true) // { on = onList; host.name = hostName; };
      config.${namespace} = lib.mapAttrs (np: v: v // resolved.users.${user}.${np}) resolved.host // { on = resolved.usersOn.${user}; host.name = host; };
    };
}
