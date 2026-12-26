# Conformance (DESIGN §8): every .nix file under `conformance.modules` is in a primitive or recorded as pending, with its debt.
# A part of the compiler: see default.nix (how parts are joined) and docs/CONTRACT.md.
{ lib, self, root, conformance, ... }:
let
  inherit (builtins) attrNames concatMap elem filter isList length;
  inherit (self) files kinds ownedKinds M err warn names relative nixFiles catalog codeOf
    pendingKinds debtOf conformanceReport isLegacy legacyDebt;
  recordedTable = if conformance == null || !(builtins.pathExists conformance.pending) then { }
    else lib.importTOML conformance.pending;
in
{
  # Where [pending], [legacy] and [disconnected] are recorded, for the messages that name it.
  pendingFileName = if conformance == null then null else relative conformance.pending;

  # [disconnected] (DESIGN §18): a node that is deliberately not in use, with the date it
  # stopped and why. Declaring it is what tells a decision from an oversight: `check`
  # suggests `unused_primitive` only for the ones nobody declared, and `ariadne disconnected`
  # lists them all. The code and the catalog entry stay — disconnecting is not deleting.
  disconnectedRecorded = recordedTable.disconnected or { };
  # Conformance: the whole repository follows the design, not only what was migrated.
  # Debt = how often a file names `host` or `username` in code (comments aside).
  # A pending file becomes a real primitive: `legacy` is not an intended kind.
  pendingKinds = lib.remove "legacy" kinds ++ ownedKinds ++ [ "glue" "mixed" ];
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
        recorded = if builtins.pathExists conformance.pending then lib.importTOML conformance.pending else { };
        pending = recorded.pending or { };
        all = lib.unique (concatMap (d: map relative (nixFiles d)) conformance.modules);
        sourcesOf = ps: lib.unique (concatMap (p: map relative (p.sources or [ ])) ps);
        inPrimitives = sourcesOf catalog;
        inLegacy = sourcesOf legacyNodes;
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
              # A pending entry carries the date it was recorded, so `check` can say how old
              # it is. Without a clock, one sat here for 157 days looking finished: its debt
              # was 0, which was true and meant nothing, because its problem was not naming a
              # host — it was being outside the graph at all.
              ++ lib.optional (!(entry ? since))
                (e (M "compiler.pending_no_date" { file = f; pending = pendingFile; }))
              ++ lib.optional (actual > recorded) (e (M "compiler.debt_up" { file = f; was = recorded; now = actual; pending = pendingFile; }));
            warnings = lib.optional (actual < recorded) (warn pendingFile (M "compiler.debt_down" { file = f; was = recorded; now = actual; pending = pendingFile; }));
          };
        checked = map ofFile legacy;
        stale = map (f: e (M "compiler.stale_pending" { file = f; pending = pendingFile; }))
          (filter (f: !(elem f legacy)) (attrNames pending));

        # Legacy nodes (DESIGN §12): each one is recorded under [legacy] with its debt
        # (its lines of code), which, like a pending file's, can only go down.
        legacyNodes = filter (p: p ? name && isLegacy p) catalog;
        legacyRecorded = recorded.legacy or { };
        ofLegacy = p:
          let
            entry = legacyRecorded.${p.name} or null;
            actual = legacyDebt p;
            was = entry.debt or 0;
            args = { node = p.name; inherit was; now = actual; debt = actual; pending = pendingFile; };
          in
          if entry == null then { errors = [ (e (M "compiler.legacy.unrecorded" args)) ]; warnings = [ ]; }
          else {
            errors = lib.optional (actual > was) (e (M "compiler.legacy.debt_up" args));
            warnings = lib.optional (actual < was) (warn pendingFile (M "compiler.legacy.debt_down" args));
          };
        checkedLegacy = map ofLegacy legacyNodes;
        staleLegacy = map (n: e (M "compiler.legacy.stale" { node = n; pending = pendingFile; }))
          (filter (n: !(lib.any (p: p.name == n) legacyNodes)) (attrNames legacyRecorded));
      in {
        errors = concatMap (x: x.errors) (checked ++ checkedLegacy) ++ stale ++ staleLegacy;
        warnings = concatMap (x: x.warnings) (checked ++ checkedLegacy);
        summary = {
          files = length all;
          in_primitives = length (filter (f: elem f inPrimitives && !(elem f inLegacy)) all);
          in_legacy = length (filter (f: elem f inLegacy) all);
          legacy = length legacyNodes;
          legacy_debt = lib.foldl' (a: p: a + legacyDebt p) 0 legacyNodes;
          pending = length legacy;
          # Each pending file with the date it was recorded, so the CLI can print its age
          # (Nix cannot know today's date in a pure evaluation).
          pending_files = map (f: {
            file = f;
            kind = toString ((pending.${f} or { }).kind or "-");
            since = let v = (pending.${f} or { }).since or null; in if v == null then null else toString v;
          }) legacy;
          debt = lib.foldl' (a: f: a + debtOf (builtins.readFile (root + "/${f}"))) 0 legacy;
          by_kind = lib.foldl' (acc: f: let k = (pending.${f} or { }).kind or "unclassified"; in acc // { ${k} = (acc.${k} or 0) + 1; }) { } legacy;
        };
      };
}
