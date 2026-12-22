# Conformance (DESIGN §8): every .nix file under `conformance.modules` is in a primitive or recorded as pending, with its debt.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, root, conformance, ... }:
let
  inherit (builtins) attrNames concatMap elem filter isList length;
  inherit (self) files kinds ownedKinds M err warn names relative nixFiles catalog codeOf
    pendingKinds debtOf conformanceReport;
in
{
  # Conformance: the whole repository follows the design, not only what was migrated.
  # Debt = how often a file names `host` or `username` in code (comments aside).
  pendingKinds = kinds ++ ownedKinds ++ [ "glue" "mixed" ];
  debtOf = text:
    let
      code = codeOf text;
      parts = builtins.split "(^|[^A-Za-z0-9_.-])(host|username)([^A-Za-z0-9_-]|$)" code;
    in
    length (filter isList parts);
  conformanceReport =
    if conformance == null then { errors = [ ]; warnings = [ ]; summary = null; }
    else
      let
        pendingFile = relative conformance.pending;
        pending = if builtins.pathExists conformance.pending then (lib.importTOML conformance.pending).pending or { } else { };
        all = lib.unique (concatMap (d: map relative (nixFiles d)) conformance.modules);
        inPrimitives = lib.unique (concatMap (p: map relative (p.sources or [ ])) catalog);
        legacy = filter (f: !(elem f inPrimitives)) all;
        e = err "conformance" pendingFile;
        ofFile = f:
          let
            entry = pending.${f} or null;
            actual = debtOf (builtins.readFile (root + "/${f}"));
            recorded = entry.debt or 0;
          in
          if entry == null then { errors = [ (e (M "compiler.unclassified" { file = f; pending = pendingFile; debt = actual; })) ]; warnings = [ ]; }
          else {
            errors = lib.optional (!(elem (entry.kind or null) pendingKinds))
                (e (M "compiler.bad_pending_kind" { file = f; kind = toString (entry.kind or "-"); valid = names pendingKinds; }))
              ++ lib.optional (actual > recorded) (e (M "compiler.debt_up" { file = f; was = recorded; now = actual; pending = pendingFile; }));
            warnings = lib.optional (actual < recorded) (warn pendingFile (M "compiler.debt_down" { file = f; was = recorded; now = actual; pending = pendingFile; }));
          };
        checked = map ofFile legacy;
        stale = map (f: e (M "compiler.stale_pending" { file = f; pending = pendingFile; }))
          (filter (f: !(elem f legacy)) (attrNames pending));
      in {
        errors = concatMap (x: x.errors) checked ++ stale;
        warnings = concatMap (x: x.warnings) checked;
        summary = {
          files = length all;
          in_primitives = length (filter (f: elem f inPrimitives) all);
          pending = length legacy;
          debt = lib.foldl' (a: f: a + debtOf (builtins.readFile (root + "/${f}"))) 0 legacy;
          by_kind = lib.foldl' (acc: f: let k = (pending.${f} or { }).kind or "unclassified"; in acc // { ${k} = (acc.${k} or 0) + 1; }) { } legacy;
        };
      };
}
