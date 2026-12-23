# Ariadne

[English](README.md) · **Español**

[![ci](https://github.com/ZeroCode0c/ariadne/actions/workflows/ci.yml/badge.svg)](https://github.com/ZeroCode0c/ariadne/actions/workflows/ci.yml)
![Nix flake](https://img.shields.io/badge/nix-flake-5277C3)
[![MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Un compilador de configuración para flakes de NixOS: módulos generales escritos una
vez, las diferencias entre máquinas y usuarios como datos comprobados, y un grafo que
dice de qué está hecha cada máquina y por qué.**

- **Sin `if host == …` en los módulos.** Un módulo nunca ve la máquina ni el usuario;
  lo que depende de ellos es un hueco con tipo que se rellena desde los datos.
- **Apagar es cortar un nodo.** `off = ["git/aliases"]` en una máquina, a cualquier
  profundidad, sin tocar el conjunto compartido y sin `mkForce`.
- **Cada valor dice de dónde viene.** `ariadne explain laptop git.editor` lista cada
  capa y marca la que gana.
- **Máquinas que dependen unas de otras.** Un cliente lee el nombre y el puerto de su
  servidor de un rol; mover el servidor es una línea.
- **Ediciones que se comprueban solas.** `ariadne spec` escribe un cambio solo si todas
  las máquinas siguen compilando, y avisa cuando un archivo compartido cambiaría más
  máquinas de las que querías.

## El problema

Un flake de NixOS para varias máquinas crece por acumulación. Una herramienta acaba
repartida en varios archivos (el paquete aquí, su alias en el módulo de la shell, su
grupo en el del usuario), las diferencias entre máquinas se vuelven `if host == "…"` o
`lib.mkIf` dentro de módulos que deberían ser generales, sobrescribir un módulo
compartido en una máquina pide `mkForce` o `disabledModules`, y la única forma de saber
qué tiene una máquina y por qué es leer todos los módulos que podrían tocarla. Ariadne
saca la parte de cada máquina de los módulos y la pone en datos que el compilador
comprueba y sabe explicar.

## Ideas principales

- **Primitivas con mitades.** Una primitiva es un directorio: `default.nix` declara su
  nombre, su tipo (`package`, `program`, `service`, `policy`, `setting`, `fact`) y sus
  *huecos* (cada uno con un tipo y un ámbito: `host`, `user` o `user@host`); `nixos.nix`
  y `home.nix` son sus mitades de sistema y de Home Manager. Una primitiva puede tener
  *fragmentos* (lo que pone dentro de otra herramienta, como alias en la shell) que
  llegan y se van con ella.
- **Conjuntos.** Un grupo con nombre de primitivas y otros conjuntos, con valores. Un
  papel de máquina («estación de trabajo») y un ecosistema («docker») son los dos
  conjuntos. Las máquinas y los usuarios los usan (`use`).
- **Encendido es alcanzable; cortes por camino.** Un nodo está encendido en una máquina
  si se alcanza desde lo que la máquina usa. `off` corta un nodo a cualquier
  profundidad, en el archivo de quien usa el conjunto; lo que solo se alcanzaba a través
  de él se va también, y nada más cambia.
- **Decide el más cercano, y `explain` lo enseña.** Valor por defecto < conjunto <
  archivo propio de la máquina o del usuario < archivo del usuario para una máquina. Dos
  conjuntos que no coinciden son un error, no un accidente del orden de una lista. Las
  listas `union` suman todas las capas, y los mapas `keys` clave a clave: un archivo que
  da una clave la añade al resto.
- **Lo uniforme no se ve.** El grafo solo registra diferencias: qué máquina corta un
  nodo o cambia el valor de un conjunto (una *desviación*), y sugiere ordenar (un nodo
  que cortan todos los que usan un conjunto, un conjunto que nadie usa).
- **Roles entre máquinas.** Un conjunto declara roles (`server`, `client`); una máquina
  toma uno (`take`); un hueco lee su valor de quien tiene un rol. Dos servidores, o
  ninguno, es un error.
- **Adopción de lo que ya hay.** Un módulo existente de una máquina entra en el grafo
  como un nodo `legacy`, montado tal cual: visible, cortable, limitado a sus máquinas y
  contado como deuda que solo puede bajar.
- **Nix o TOML.** La especificación son archivos TOML (`hosts/<H>/host.toml`,
  `users/<U>/user.toml`, `users/<U>/on/<H>.toml`, `sets/<S>.toml`), el mismo árbol como
  un attrset de Nix, o los dos. Son un mismo nivel: un valor que los dos dan distinto es
  un error, no una precedencia escondida.
- **Ediciones vigiladas, como operaciones.** `ariadne spec` edita el TOML (conservando
  los comentarios), vuelve a evaluar y deshace la edición si se rompe alguna máquina.
  Cada edición existe también como una *op* canónica, registrada en trailers de los
  commits, para que las herramientas puedan repetir ediciones y saber cuáles conmutan.

Lo que sale son módulos normales de NixOS y Home Manager: se sigue construyendo con
`nixos-rebuild`, y las opciones que no son huecos funcionan como siempre.

## Inicio rápido

```sh
mkdir machines && cd machines
nix flake init -t github:ZeroCode0c/ariadne#compiler   # 2 máquinas, 1 usuario, 4 primitivas
git init && git add -A                       # un flake solo ve los archivos que Git conoce
nix run . -- check                           # desktop: ok, laptop: ok
nix run . -- graph laptop                    # qué tiene laptop, cada valor con su origen
nix run . -- explain laptop git.editor       # todas las capas, la ganadora marcada
nix run . -- explain laptop cache-client.server   # "desktop", leído de un rol
nix run . -- spec off host:desktop git/aliases    # el diff de la edición; --yes la escribe
git commit -qm init
sed -i 's/port = 5001 /port = 5002 /' hosts/desktop/host.toml
nix run . -- diff HEAD                       # qué le hace eso a cada máquina
```

El [README de la plantilla](templates/compiler/README.md) (en inglés) explica qué
enseña cada paso. En un flake propio:

```nix
c = ariadne.lib.compiler { lib = nixpkgs.lib; root = ./.; primitives = [ ./modules/git ]; };
nixosConfigurations.desktop = nixpkgs.lib.nixosSystem { modules = [ (c.nixos "desktop") ]; };
# Home Manager: (c.home "desktop" "alice")
ariadne.graph = c.graph [ "desktop" ];
```

## Comandos

`ariadne [--flake RUTA] [--lang CÓDIGO] <comando> …`. Cada comando tiene una forma
`--json` cuyos documentos fija el [contrato](docs/SPEC.md).

| Comando | Qué hace |
|---|---|
| `graph [HOST [PRIMITIVA]]`, `graph --sets` | las máquinas, qué tiene cada una con cada valor y su origen, los conjuntos y quién los usa |
| `check` | errores y avisos por máquina; sale con 1 si hay algún error |
| `explain HOST P.S [--user U]` | un valor y cada capa que lo da, la ganadora marcada |
| `spec OP DESTINO …` | edita la especificación (`set`, `unset`, `add`, `remove`, `attach`, `detach`, `off`, `on`; conjuntos y roles: `new-set`, `rm-set`, `describe`, `take`, `untake`; `spec batch` para varias); enseña el diff y, con `--yes`, lo escribe solo si el flake sigue compilando |
| `ops REV`, `ops REV1..REV2`, `ops commutes`, `ops infer` | las ediciones registradas en los commits, si reproducen cada commit, si dos ediciones conmutan y las ediciones de los cambios sin commit |
| `diff REV1 [REV2]`, `diff --graphs A B` | qué le hace un cambio a cada máquina y usuario: nodos encendidos y apagados, valores con la capa de cada lado, roles, errores nuevos y arreglados |
| `commands` | los subcomandos y las rutas de caché, para los front ends que envuelven Ariadne |

## Estado

**Experimental.** Funciona en una configuración real de varias máquinas y tiene una
batería de pruebas amplia (las reglas del compilador comprobadas de forma exhaustiva
donde se puede, pruebas de propiedades para la fuente Nix y para las ops), pero aún no
tiene más usuarios y sus interfaces pueden cambiar antes de la 1.0. El documento del
grafo está versionado (esquema 2), así que quien lo lee puede rechazar un esquema que no
conoce. Ariadne **no** gestiona secretos, no despliega ni instala máquinas, y no se ha
probado con decenas de máquinas. Mira [cómo se compara](docs/COMPARISON.md) (en inglés)
con los módulos normales, den y Clan.

## Documentación

- [docs/DESIGN.es.md](docs/DESIGN.es.md): por qué es como es (en inglés:
  [DESIGN.md](docs/DESIGN.md)).
- [docs/SPEC.md](docs/SPEC.md) (en inglés): el contrato: archivos, reglas, errores, el
  documento del grafo y cada comando.
- [docs/COMPARISON.md](docs/COMPARISON.md) (en inglés): las mismas tareas con módulos
  normales de NixOS, den, Clan y Ariadne.
- [templates/compiler](templates/compiler/README.md): el ejemplo de arriba.
- [CHANGELOG.md](CHANGELOG.md).

## Desarrollo

```sh
nix flake check -L        # pruebas del compilador, pytest y la especificación de la plantilla
nix flake check -L --no-write-lock-file ./templates/compiler --override-input ariadne "path:$PWD"
python -m pytest -q       # solo las pruebas de la CLI
```

La CLI es Python sin más dependencias que la biblioteca estándar; llama a `nix`. Los
mensajes están en inglés y en español (`ariadne/i18n/`), y una prueba comprueba que los
dos catálogos tienen las mismas claves.

## Licencia

[MIT](LICENSE).
