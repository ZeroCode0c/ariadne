{
  description = "Two machines and one user, specified with Ariadne";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    home-manager.url = "github:nix-community/home-manager";
    home-manager.inputs.nixpkgs.follows = "nixpkgs";
    ariadne.url = "github:ZeroCode0c/ariadne";
    ariadne.inputs.nixpkgs.follows = "nixpkgs";
  };

  outputs = { nixpkgs, home-manager, ariadne, ... }:
    let
      c = import ./ariadne.nix { inherit (nixpkgs) lib; compiler = ariadne.lib.compiler; };
      hosts = [ "desktop" "laptop" ];
      users = host: (builtins.fromTOML (builtins.readFile ./hosts/${host}/host.toml)).users;
      machine = host: nixpkgs.lib.nixosSystem {
        system = "x86_64-linux";
        modules = [
          ./hardware.nix
          { networking.hostName = host; }
          (c.nixos host)
          home-manager.nixosModules.home-manager
          {
            home-manager.useGlobalPkgs = true;
            home-manager.useUserPackages = true;
            home-manager.users = nixpkgs.lib.genAttrs (users host) (user: {
              imports = [ (c.home host user) ];
              home.stateVersion = "25.11";
            });
            users.users = nixpkgs.lib.genAttrs (users host) (_: { isNormalUser = true; });
          }
        ];
      };
    in
    {
      nixosConfigurations = nixpkgs.lib.genAttrs hosts machine;

      # What `ariadne graph|check|explain` read.
      ariadne.graph = c.graph hosts;

      packages = nixpkgs.lib.genAttrs [ "x86_64-linux" "aarch64-linux" ] (system: {
        default = ariadne.packages.${system}.ariadne;
      });
    };
}
