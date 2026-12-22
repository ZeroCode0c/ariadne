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

      # `nix flake init -t github:ZeroCode0c/ariadne#compiler`: two machines, one user,
      # four primitives, a set, a cut and a role between the machines.
      templates = rec {
        compiler = {
          path = ./templates/compiler;
          description = "Two NixOS machines and one user, specified with Ariadne";
        };
        default = compiler;
      };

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
          # The template's spec compiles with this compiler and has no errors. Its NixOS
          # configurations (which need home-manager) are checked in CI with
          # `nix flake check ./templates/compiler --override-input ariadne .`.
          template =
            let
              c = import ./templates/compiler/ariadne.nix { inherit (pkgs) lib; compiler = self.lib.compiler; };
              graph = c.graph [ "desktop" "laptop" ];
              bad = pkgs.lib.filterAttrs (_: h: h.errors != [ ]) graph.hosts;
            in
            if bad == { } && graph.roles.cache.server == [ "desktop" ]
            then pkgs.runCommand "ariadne-template" { } "touch $out"
            else throw "ariadne template does not compile cleanly: ${builtins.toJSON (pkgs.lib.mapAttrs (_: h: h.errors) bad)}";
          # pytest runs in the package's checkPhase.
          pytest = self.packages.${pkgs.stdenv.hostPlatform.system}.ariadne;
        });
    };
}
