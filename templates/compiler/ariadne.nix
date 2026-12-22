# This flake as an instance of Ariadne's compiler: which primitives it has. The spec
# (who uses what, with which values) is in hosts/, users/ and sets/.
{ lib, compiler }:
compiler {
  inherit lib;
  root = ./.;
  primitives = [
    ./modules/packages
    ./modules/git
    ./modules/cache-server
    ./modules/cache-client
  ];
}
