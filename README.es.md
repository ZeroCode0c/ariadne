# Ariadne

[English](README.md) · **Español**

Un compilador de configuración para flakes de NixOS, y una CLI sobre el grafo que produce.

Escribes una vez módulos generales (*primitivas*) y dices por máquina, por usuario y en
*conjuntos* con nombre cuáles están encendidas y con qué valores (archivos de
especificación en TOML, en Nix o en los dos). Ariadne comprueba la especificación al evaluar el flake, la
convierte en módulos de NixOS y Home Manager, y publica un grafo de qué compone cada
máquina y por qué. La CLI `ariadne` enseña ese grafo (`graph`, `check`, `explain`), compara
dos grafos o dos revisiones del flake (`diff`) y edita la especificación que hay detrás
(`spec`), conservando un cambio solo si el flake sigue compilando y avisando cuando un
archivo compartido cambiaría más máquinas de las que se quería. `ops` lee las ediciones
registradas en los commits (operaciones canónicas y versionadas en trailers
`Ariadne-Op:`) y dice cuáles conmutan; `commands` las lista todas para front ends como
nixctl.

**Estado: experimental.** Las interfaces pueden cambiar. Contrato: [docs/SPEC.md](docs/SPEC.md);
diseño: [docs/DESIGN.es.md](docs/DESIGN.es.md) ([en inglés](docs/DESIGN.md)).

```nix
# flake.nix
c = ariadne.lib.compiler { lib = nixpkgs.lib; root = ./.; primitives = [ ./modules/foo ]; };
nixosConfigurations.desktop = nixpkgs.lib.nixosSystem { modules = [ (c.nixos "desktop") ]; };
ariadne.graph = c.graph [ "desktop" ];
```

Licencia MIT.
