{
  description = "Ariadne: a configuration compiler for NixOS flakes, and the CLI over its graph";

  inputs.nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      # The configuration compiler (docs/SPEC.md §2): a flake gives it its primitives and
      # spec files and gets NixOS / Home Manager modules and the graph the CLI reads.
      lib.compiler = import ./nix/compiler;

      # The CLI: graph | check | explain | spec (docs/SPEC.md §1). Needs `nix` on PATH.
      packages = forAll (pkgs: rec {
        ariadne = pkgs.python3Packages.buildPythonApplication {
          pname = "ariadne";
          version = "0.1.0";
          pyproject = true;
          src = self;
          build-system = [ pkgs.python3Packages.setuptools ];
          nativeCheckInputs = [ pkgs.python3Packages.pytestCheckHook pkgs.git ];
          preCheck = ''
            export HOME=$TMPDIR
            patchShebangs tools tests
          '';
          meta = {
            description = "Configuration compiler for NixOS flakes, and the CLI over its graph";
            license = pkgs.lib.licenses.mit;
            mainProgram = "ariadne";
            platforms = pkgs.lib.platforms.linux;
          };
        };
        default = ariadne;
      });

      checks = forAll (pkgs:
        let failing = import ./nix/compiler/tests { inherit (pkgs) lib; }; in {
          compiler =
            if failing == [ ] then pkgs.runCommand "ariadne-compiler-tests" { } "touch $out"
            else throw "ariadne compiler tests failing:\n  ${pkgs.lib.concatStringsSep "\n  " failing}";
          # pytest runs in the package's checkPhase.
          pytest = self.packages.${pkgs.stdenv.hostPlatform.system}.ariadne;
        });
    };
}
