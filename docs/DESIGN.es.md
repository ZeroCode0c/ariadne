# Diseño del grafo de configuración

[English](DESIGN.md) · **Español**

Este documento explica **por qué** el grafo de configuración es como es. La
[SPEC](SPEC.md) (§1 y §2) dice qué hace cada comando y cada archivo; aquí está la filosofía que
debe seguir cualquier cambio. Si vas a tocar el compilador, añadir una primitiva,
crear un conjunto o dibujar el atlas, léelo entero primero. Si algo de lo que
quieres hacer contradice este documento, el cambio está mal planteado o este
documento necesita revisarse antes; no lo resuelvas con una excepción callada.

Al final (§10) se dice qué parte está implementada y cuál no; §11 a §14 son lo
añadido después (fuentes de la especificación, nodos heredados, roles entre
máquinas, operaciones).

---

## 1. El problema

Una configuración de NixOS para varias máquinas crece por acumulación. Cada
herramienta nueva se reparte en varios archivos (el paquete aquí, su alias en la
configuración de la shell, su grupo en la del usuario), las diferencias entre
máquinas se escriben como `if host == "…"` dentro de módulos que deberían ser
generales, y la única forma de saber qué tiene una máquina y por qué es recordarlo.

Lo que se quiere es poder **ver** la configuración como un grafo, a la
profundidad que haga falta (máquinas, ecosistemas, herramientas, la configuración
inmediata de una herramienta), y **editarla** desde ahí: conectar un ecosistema a
una máquina, apagar una pieza concreta en una sola máquina, copiar una
configuración entera a otra máquina o agrupar máquinas. Y que un compilador impida
romper las abstracciones, para no depender de la memoria de quien escribe.

Dos ideas sostienen todo lo demás:

1. **El orden visual sale del orden estructural.** Si las piezas del sistema están
   bien clasificadas, la vista sale ordenada sola. No se arregla el desorden
   dibujándolo bonito.
2. **Un ecosistema no es una pieza.** Docker no es una cosa: es un servicio, una
   interfaz de terminal, unos alias y un permiso. Tratar un ecosistema como una
   primitiva es la fuente principal del desorden.

## 2. Dos ejes: qué es una pieza y para qué sirve

Cada pieza de configuración tiene un **tipo**, rígido y único, que dice qué *es*.
Además puede **pertenecer** a cualquier número de conjuntos, que dicen para qué
*sirve*. Son ejes independientes y no se mezclan nunca.

### 2.1 Tipos de primitiva

| Tipo | Qué es | Ejemplos |
|---|---|---|
| **Hecho** | Algo verdadero de la máquina, no una preferencia | discos, GPU, interfaz Wi-Fi, `stateVersion` |
| **Política** | Comportamiento de todo el sistema sin herramienta propia | locale, zram, GC de Nix, firewall |
| **Paquete** | Un binario disponible y nada más | `jq`, `ripgrep` |
| **Programa** | Una herramienta con su configuración | git, yazi, tmux, lazydocker |
| **Servicio** | Un proceso que corre solo, con estado y quizá puertos o secretos | el motor de docker, mpd, jellyfin |
| **Ajuste** | Un valor tipado que no es sí/no | perfil gráfico, distribución de teclado, kernel |

Hay dos tipos más que nunca son primitivas por sí solos: son **nodos propios**, que
declara la primitiva de la que salen (§2.2):

| Tipo | Qué es | Ejemplos |
|---|---|---|
| **Fragmento** | Lo que una primitiva aporta *dentro de otra* | los alias de lazydocker en zsh, un lenguaje en Neovim |
| **Efecto** | Un script que cambia estado fuera del store al activar | crear `~/projects`, sembrar la caché de un tema |

Y un tipo es la excepción que admite que las reglas aún no se cumplen:
**`legacy`**, un módulo existente de una máquina metido en el grafo como un solo
nodo (§12).

**Regla:** una primitiva tiene **un solo tipo**. Si para describir algo necesitas
dos tipos («es un servicio y además trae una TUI»), son dos primitivas y,
probablemente, un conjunto que las agrupa.

Lo que parece un tipo y no lo es, es un **atributo** de una primitiva: su origen
(nixpkgs, overlay, input propio), cómo se configura (Nix, dots, mixta), su ámbito
(sistema, usuario) o su rol en una relación entre máquinas (servidor, cliente).

### 2.2 Fragmentos y efectos cuelgan de su origen

Un fragmento no se pone ni se quita por sí solo: **lo arrastra su origen**. Los
alias de lazydocker existen porque lazydocker está; si lazydocker se apaga, sus
alias desaparecen con él, sin que nadie tenga que acordarse de quitarlos de la
configuración de zsh. Por eso un fragmento se declara **junto a su origen** y no en
el archivo de destino. El destino (zsh) no sabe de quién le llegan las piezas.

Lo mismo vale para los efectos: pertenecen a su dueño.

En el grafo, un fragmento es un nodo hijo de su origen, con una arista hacia su
destino. Se puede apagar por separado (lazydocker sí, sus alias no), pero nunca se
puede encender sin su origen. Por eso `use` no puede nombrarlo: un fragmento en `use`
sería un camino hasta él que no pasa por su origen, encendido incluso donde su
origen está cortado. Para quedarse solo con algunos fragmentos de un origen, se usa
el origen y se cortan los demás con `off`; el compilador lo dice (`owned_in_use`).

### 2.3 Conjuntos

Un **conjunto** es un nodo con nombre que contiene primitivas y otros conjuntos.
No tiene tipo, porque es heterogéneo por naturaleza. Hay dos usos, que son el mismo
mecanismo:

- **Ecosistema:** lo que sirve a un propósito (docker, python, música).
- **Rol de máquina:** lo que se asigna a varias máquinas («dev», «escritorio
  completo»). Es la forma de agrupar máquinas: un rol es un conjunto puesto en
  todas ellas.

Un conjunto es independiente de las máquinas y de los usuarios: lo pone quien lo
quiera. El caso que motivó esto es un conjunto como `bob`, con lo que necesita una
persona que no es ni una máquina ni un usuario del sistema: lo pone la máquina
donde trabaje.

## 3. Lo general y lo específico

Toda primitiva se parte en dos lados que no se tocan:

- **Lo general** vive en el directorio de la primitiva: su interfaz (los *huecos*,
  campos que la primitiva no decide) y su implementación, escrita solo en función
  de esos huecos.
- **Lo específico** vive fuera, como datos: qué máquina o qué usuario la usa y con
  qué valores.

**Un módulo general nunca sabe para quién se construye.** No recibe el nombre de la
máquina ni el del usuario, y no puede preguntar por ellos. Lo que dependa de quién
lo usa es un hueco, y el valor lo pone el lado específico. Esto no es una
recomendación de estilo: el compilador quita esos argumentos y rechaza el módulo
que los pide (§8).

### 3.1 Quién decide qué: los alcances

Cada hueco declara quién lo decide; la tabla dice el archivo propio donde se
escribe cada uno:

| Alcance | Lo decide | Dónde se escribe | Ejemplo |
|---|---|---|---|
| `host` | la máquina | `hosts/<H>/host.toml` | que el motor de docker corra |
| `user` | el usuario, en cualquier máquina | `users/<U>/user.toml` | su identidad de git |
| `user@host` | el usuario, en una máquina concreta | `users/<U>/on/<H>.toml` | su carpeta de música en desktop |

Ese es el sitio más cercano, no el único. Un conjunto puede dar un valor de
cualquier alcance (lo ponen tanto máquinas como usuarios), y el archivo de un
usuario para una máquina, `on/<H>.toml`, también puede dar sus huecos `user`, solo
para esa máquina (está más cerca que su archivo general, §5).

**El usuario es una abstracción propia, no un detalle de la máquina.** Lo suyo
viaja con él a cualquier máquina que lo aloje. La máquina dice a quién aloja y nada
más sobre él.

## 4. El grafo

```
máquina ──usa──▶ conjunto ──contiene──▶ conjunto ──contiene──▶ primitiva ──▶ fragmento
   │                                                              │
   └──usa──▶ primitiva                                    huecos con valores
usuario ──usa──▶ …   (lo mismo, con sus propias aristas)
```

- Los **nodos** son conjuntos, primitivas y fragmentos. Cada uno tiene un nombre
  único en todo el grafo: un conjunto y una primitiva no pueden llamarse igual.
  Por eso el ecosistema se llama `docker` y su servicio `docker-engine`.
- Las **aristas de uso** salen de quien pone algo (una máquina, un usuario, un
  conjunto) hacia lo que pone.
- **Un nodo es uno solo, compartido.** Dos máquinas que usan `docker` están
  conectadas al mismo nodo, no a dos copias. Copiar una configuración a otra
  máquina es conectar esa máquina al mismo conjunto, nunca duplicar valores.

### 4.1 Encendido es alcanzable

**Una primitiva está encendida para quien la usa si y solo si es alcanzable desde
sus aristas de uso.** No hay un interruptor aparte que haya que mantener en
sincronía con el grafo: estar conectado *es* estar encendido.

Para una máquina, lo alcanzable se calcula desde lo que pone su `host.toml`. Para
un usuario en esa máquina, desde lo que pone la máquina más lo que pone él. Un
conjunto que llega por dos caminos (un rombo) cuenta una sola vez.

### 4.2 Apagar es cortar un nodo, a cualquier profundidad

Quien usa un conjunto puede apagar **cualquier nodo de su árbol, por profundo que
esté**, sin tocar el conjunto:

```toml
# hosts/laptop/host.toml
use = ["dev"]              # dev contiene docker, que contiene lazydocker
off = ["lazydocker"]       # en laptop, lazydocker no; el resto de dev, sí
```

La regla es de alcanzabilidad: **se quita el nodo cortado, y queda apagado todo lo
que solo se alcanzaba a través de él.** Lo que también llega por otro camino que no
pasa por un corte sigue encendido. Cortar `docker` apaga el motor, lazydocker y sus
alias; cortar `lazydocker` apaga lazydocker y sus alias y deja el motor; cortar el
fragmento `lazydocker/aliases` deja lazydocker sin alias.

Como cada nodo aparece una sola vez en el árbol de quien lo usa, **el nombre basta
para señalarlo**: no hacen falta rutas. Si `lazydocker` llega por `dev` y por
`ops`, cortarlo lo apaga en esa máquina, venga de donde venga. Es lo que se espera
de «en esta máquina no quiero lazydocker».

Un corte vive **en el archivo de quien usa**, nunca en el conjunto. El conjunto
sigue igual para todos los demás. En el dibujo, la máquina sigue conectada al
ecosistema; lo que cambia es su arista: lleva marcado qué partes apagó.

Un conjunto también puede cortar dentro de lo que incluye (`dev` incluye `docker`
pero sin `lazydocker`). Eso cambia el conjunto para todos los que lo usan, y es la
forma de decir «este rol nunca lleva esa pieza».

Desconectar y apagar son operaciones distintas:

- **Desconectar** es quitar la arista (`use`): la máquina deja de tener el
  ecosistema entero, y nada de él aparece en su vista.
- **Apagar** es cortar un nodo (`off`): la máquina sigue en el ecosistema y se ve
  qué parte rechazó.

### 4.3 Cortar sin romper

Apagar un nodo nunca rompe la compilación en silencio. Si otro nodo que sigue
encendido lo necesita (un fragmento sin su origen, una primitiva que requiere
otra), es un error que dice quién lo necesita y qué opciones hay: cortar también
al que lo necesita, o no cortar.

El alcance también limita los cortes. Un usuario puede apagar lo que le llega de
la máquina y tiene mitad de usuario (su TUI, sus alias), pero no un servicio de la
máquina: eso lo decide la máquina.

La regla exacta va por **mitades**: la máquina enciende y apaga las mitades de
sistema; cada usuario, las de usuario. Una primitiva con las dos (por ejemplo
`packages`) la puede traer o cortar un usuario, y eso solo afecta a su mitad de
usuario; su mitad de sistema la sigue decidiendo la máquina. Lo que no tiene
mitad de usuario (un servicio) no lo puede tocar el usuario.

Al revés, la máquina sí manda sobre lo de sus usuarios: un `off` en el archivo de
la máquina corta también lo que traen sus usuarios («en esta máquina no hay
ncmpcpp, lo traiga quien lo traiga»).

### 4.4 Lo que un conjunto pide fuera del alcance de quien lo pone

Un usuario puede poner un conjunto que contiene un servicio de la máquina (algo
sin mitad de usuario). El usuario no decide la máquina, así que eso no enciende
nada: es un **requisito**. Si la máquina no tiene ese servicio, la compilación falla diciendo «tu conjunto
necesita docker-engine y esta máquina no lo tiene; ponlo en la máquina o pon el
conjunto en la máquina». Nunca se enciende un servicio de sistema porque un
usuario lo pidió.

Lo mismo vale para los valores: un conjunto propio del usuario puede dar huecos de
alcance host, pero los decide la máquina, así que esos valores deben coincidir con
los que la máquina ya tiene (en una lista, deben estar todos sus elementos). Si no,
es un error, no una sustitución callada en ningún sentido.

## 5. Valores: el más cercano decide

Los huecos toman su valor por capas. **La regla es que decide el más cercano a
quien usa:**

1. El valor por defecto de la primitiva es el más lejano.
2. Un conjunto decide sobre lo que incluye: si `dev` fija un valor que `docker`
   también fija, gana `dev`.
3. El archivo propio de quien usa decide sobre todos sus conjuntos.
4. Para un usuario, su archivo en una máquina concreta decide sobre su archivo
   general.

Si dos conjuntos que no se contienen entre sí dan valores distintos al mismo hueco,
es un **conflicto**. No gana ninguno por orden de lista: es un error, y lo resuelve
cualquiera que esté más cerca de los dos (un conjunto que incluya a ambos, o el
archivo propio).

Las listas que se declaran como suma (`merge = "union"`) no tienen conflictos:
cada capa añade sus elementos. Así varios conjuntos pueden colgar paquetes en la
misma lista sin pisarse.

Los mapas que se declaran clave a clave (`merge = "keys"`, para conjuntos de
atributos) aplican la misma regla a cada clave: cada capa añade sus claves, y en cada
clave decide la capa más cercana que la da. Lo general se queda y lo concreto se le
suma: un valor por defecto que da tema al panel, un conjunto que se lo da al editor y
un usuario que cambia solo la terminal dan un mapa con las tres, y en una máquina el
usuario puede volver a cambiar la terminal sin repetir lo demás. Dos conjuntos que no
se contienen y dan valores distintos a la misma clave son un conflicto en esa clave,
que se resuelve como cualquier otro; un archivo que cambia la clave de un conjunto es
un desvío de esa clave. Ninguna capa quita una clave que da otra más lejana, igual que
ninguna quita un elemento de una lista `union`: lo general no se puede borrar desde
abajo por accidente. Una primitiva cuyas claves deban poder apagarse lo dice en el
tipo de su valor (un valor que lee como «ninguno»), y una cuyo mapa decida entero la
capa más cercana se queda con `merge = "single"`.

Que el archivo propio cambie un valor de un conjunto no es un error ni un aviso: es
una decisión legítima de esa máquina, y se registra como **desvío** (§6) para que
se vea.

## 6. Lo uniforme no se ve, lo distinto sí

El grafo tiene que ser legible con muchas máquinas. Por eso la diferencia es lo
único que se dibuja:

- Si todas las máquinas que usan `docker` lo usan igual, el atlas muestra solo las
  aristas: no hay nada que mirar.
- Si una máquina corta un nodo o cambia un valor, su arista lleva la marca, y el
  nodo afectado aparece apagado o distinto **solo en la vista de esa máquina**.

El compilador calcula esos **desvíos** (por conjunto: quién lo usa y, por nodo,
quién lo corta o le cambia valores), y de ellos salen **sugerencias**:

- Si **todas** las máquinas que usan un conjunto cortan el mismo nodo, ese nodo
  sobra en el conjunto: se sugiere quitarlo del conjunto.
- Si todas las que usan un conjunto le dan el mismo valor a un hueco, ese valor
  pertenece al conjunto: se sugiere moverlo.
- Si un conjunto no lo usa nadie, se dice.

Son sugerencias, no errores: el usuario decide si refactoriza. Pero el sistema
tiende a ordenarse solo, porque cada redundancia se hace visible.

## 7. Niveles de colapso

Se ve a la profundidad que haga falta, y cada nivel se puede plegar:

```
máquinas → conjuntos → conjuntos incluidos → primitivas → fragmentos y huecos → opciones de NixOS / archivos de dots
```

A veces se quiere ver un ecosistema entero, a veces una herramienta del
ecosistema, a veces la configuración inmediata de esa herramienta. Es el mismo
grafo a distintas profundidades. El atlas solo dibuja: lee el grafo que publica el
compilador (`ariadne graph --json`) y edita mediante `ariadne spec`, que vuelve a
compilar y deshace el cambio si rompe algo. Nunca escribe archivos por su cuenta ni
decide valores.

Esos archivos tienen varios escritores: una persona en un editor, el atlas, nixctl
confirmando y trayendo cambios entre máquinas. Ariadne nunca hace commit ni push; lo
que les da es una garantía sobre sus propias escrituras. Edita bajo un bloqueo por
repositorio (el mismo que toma nixctl mientras confirma), escribe un archivo solo si
sigue siendo el que se usó para planear el cambio, y al deshacer un cambio deja en
paz un archivo que otro escribió mientras tanto en lugar de tirar su trabajo. Quien
llama puede decir qué leyó (`--expect`, un hash por archivo) y se le rechaza si ya no
es así; puede pedir que el cambio se compruebe contra un commit y no contra un
árbol de trabajo sin confirmar (`--base`), para que un cambio a medias en otro lado
ni lo bloquee ni esconda un problema; y puede repetir un cambio sin que falle si ya
está hecho (`--idempotent`), que es lo que necesita una herramienta de
sincronización al reproducir cambios.

Operaciones del atlas y lo que hacen en los archivos:

| En el atlas | En los archivos |
|---|---|
| Conectar una máquina a un ecosistema | añade el conjunto a `use` en `host.toml` |
| Desconectarla | lo quita de `use` |
| Apagar un nodo en una máquina | añade el nodo a `off` en `host.toml` |
| Apagar un nodo para un usuario | añade el nodo a `off` en `user.toml` o `on/<H>.toml` |
| Quitar un nodo del ecosistema para todos | lo quita del conjunto (o lo corta dentro del conjunto) |
| Cambiar un valor en una máquina | escribe el hueco en `host.toml` (queda como desvío) |
| Cambiar una entrada de un hueco de mapa (los colores de una aplicación, por ejemplo) | `set P.S.CLAVE`: escribe solo esa clave; el mapa sigue siendo un valor, que decide entero el archivo más cercano |
| Agrupar máquinas | crea un conjunto de rol y lo conecta a cada una |
| Crear una colección (un ecosistema, un conjunto de rol, uno vacío para llenarlo) | `new-set`: crea `sets/<S>.toml`, con su descripción si se da |
| Describirla | `describe`: escribe `description` en el conjunto |
| Meter una colección en otra, o una primitiva en ella | `attach` sobre el conjunto: la añade a su `use` |
| Borrar una colección | `rm-set`: borra el archivo, solo cuando nada la usa, la corta ni toma un rol suyo |
| Dar a una máquina un rol de un conjunto | `take`: añade el rol a `[take]` en `host.toml` |
| Soltarlo | `untake`: lo quita de `[take]` |

Cada fila es una operación, y ninguna es un paquete de otras: el atlas puede ofrecer
cada arista por separado. Crear, conectar y borrar varias a la vez es un lote de ellas
(§14). Dos se niegan en lugar de adivinar:

- **Borrar un conjunto que aún se usa se niega**, con la lista de archivos que lo
  usan, lo cortan o toman un rol suyo, en lugar de limpiarlos. Cada uno es una
  decisión del dueño de otro archivo (una máquina que corta una pieza del conjunto,
  un usuario que lo trae); quitarlos en silencio sería el cambio que nadie vio (§15).
  El frontal puede ofrecer las ediciones que lo liberan, y un solo lote puede
  hacerlas y borrarlo.
- **Tomar un rol que la máquina no puede tener se niega.** Una máquina tiene un rol
  solo si lo toma y su árbol alcanza la parte del rol (§13); una toma que no alcanza
  es solo un aviso para el compilador, así que `spec` lo dice antes de escribir:
  conecta antes el conjunto (en el mismo lote, si se quiere).

Los nombres siguen la regla del compilador y nada más estricto: un conjunto no puede
llamarse como una primitiva (los nodos comparten un espacio de nombres, §4), pero sí
como una máquina o un usuario, que no son nodos.

## 8. El compilador: que la memoria no haga falta

Cada regla de este documento la comprueba el compilador; ninguna depende de que
alguien se acuerde. Las comprobaciones están en tres capas, de la más fuerte a la
más débil:

1. **Por construcción.** Lo que un módulo no recibe, no lo puede usar: las mitades
   de una primitiva reciben solo los argumentos propios del sistema de módulos
   (`config`, `options`, `lib`, `pkgs`, `modulesPath`, `utils`) y los `inputs`
   que la instancia elige darles; nunca la máquina, el usuario, `osConfig` ni
   ningún otro `specialArg`. El nombre de la máquina existe como dato
   (`<ns>.host.name`, para mostrarlo o nombrar algo), y el análisis impide que el
   código lo compare con un nombre concreto. Los valores de los huecos son opciones de solo lectura con un
   único escritor, el compilador; cualquier otro módulo que los escriba no compila,
   ni siquiera con `mkForce`.
2. **Por tipos.** Cada archivo de especificación se valida contra los huecos
   declarados: primitiva o nodo desconocido, tipo equivocado, alcance equivocado
   (diciendo en qué archivo va), conflicto, ciclo, requisito incumplido, corte que
   rompe una dependencia. **Todos los errores se informan juntos**, cada uno con el
   archivo y la forma de arreglarlo.
3. **Por análisis.** Lo que Nix no puede impedir se busca en el código: ningún
   archivo de una primitiva nombra una máquina o un usuario en su código (los
   comentarios no cuentan), ni lleva rutas absolutas bajo `/home/` (una ruta del
   repo como `modules/home/…` no lo es).

Y una comprobación de **conformidad**, que el flake activa listando sus
directorios de módulos (`conformance.modules`; la intención es todo el
repositorio, no solo lo ya migrado): cada módulo de ahí es parte de una primitiva
(o de un nodo heredado, §12) o figura en una lista explícita de pendientes con su
tipo previsto. Los módulos que todavía ramifican por máquina
son deuda conocida y anotada; la deuda se muestra y **solo puede bajar**. Un módulo
nuevo que no está clasificado, o que ramifica por máquina, es un error.

Un solo vocabulario: los archivos y las declaraciones usan siempre los mismos
nombres en inglés (`use`, `off`, `slots`, `scope`…). Traducir archivos de
configuración solo duplica lo que el compilador tiene que entender. Lo único
traducido son los mensajes.

## 9. Cómo decidir dónde va algo

Ante una pieza nueva, en este orden:

1. **¿Es verdad de la máquina, no una preferencia?** Es un hecho, en el
   `host.toml` de esa máquina.
2. **¿Es un binario sin configuración?** Un paquete: una entrada en una lista de
   paquetes (de la máquina, del usuario o de un conjunto).
3. **¿Es una herramienta que se configura?** Un programa. **¿Corre sola, con
   estado?** Un servicio. **¿Es un valor elegible?** Un ajuste. **¿Es
   comportamiento general sin herramienta?** Una política. Cada uno es una
   primitiva propia.
4. **¿Es algo que una herramienta mete en otra** (un alias en zsh, un lenguaje en
   Neovim, un grupo de usuario)? Un fragmento, declarado junto a su origen.
5. **¿Es un script que toca estado fuera del store?** Un efecto, de su dueño.
6. **¿Son varias piezas que van juntas para un propósito o un rol?** Un conjunto.
   Nunca una primitiva más grande.
7. **¿Depende de quién lo usa?** Es un hueco de la primitiva, con el alcance de
   quien lo decide. Nunca un `if` dentro del módulo.

Errores que este diseño existe para evitar:

- Una primitiva que mezcla tipos. La primera primitiva docker metía el servicio,
  lazydocker y los alias en una sola, y por eso no se podía apagar solo la TUI.
- Un `if host == "…"` dentro de un módulo general.
- Copiar valores entre máquinas en lugar de poner el mismo conjunto.
- Declarar un fragmento en el archivo de destino (el alias en `zsh.nix`) en lugar
  de junto a su origen.
- Poner en la máquina lo que es del usuario, o al revés.
- Resolver un caso raro con una excepción en el compilador en lugar de revisar
  este documento.

## 10. Estado

Implementado (SPEC §2): todo lo de §2 a §8 y de §11 a §14, salvo lo que se lista
abajo. Primitivas con huecos y alcances; nodos propios (fragmentos y efectos) que
cuelgan de su origen; `use` y `off` en máquinas, usuarios y conjuntos, con
encendido por alcanzabilidad y cortes a cualquier profundidad; dependencias
(`needs`); requisitos; «el más cercano decide», con desvíos en lugar de avisos;
sugerencias (nodo que todos cortan, conjunto sin usar); mitades que no ven la
máquina ni el usuario; opciones de solo lectura; la comprobación de nombres; la
conformidad con la deuda anotada; la especificación escrita en TOML, en Nix o en
las dos (§11); los nodos heredados (§12); los roles entre máquinas (§13); el grafo
publicado (esquema 2, con su JSON Schema) y `ariadne graph|check|explain|spec` (y
`nixctl`, que lo envuelve), con `spec off|on` para cortar y deshacer.

Pendiente:

1. **El atlas** (§7): un visor que lee el grafo y edita con `ariadne spec`, y que
   dibuja las aristas de rol (§13) aparte de las de uso.
2. La sugerencia de mover un valor que todos repiten al conjunto (§6).
3. **Migrar** lo que queda en la lista de pendientes y en los nodos heredados,
   empezando por la deuda más alta.

## 11. Fuentes de la especificación: Nix y TOML

Los archivos de especificación son TOML porque TOML es datos: la CLI y el atlas
pueden leerlo, editarlo conservando los comentarios y comprobar la edición (SPEC
§1.5). Pero hay valores más fáciles de escribir en Nix (uno calculado a partir de
otro, una lista compartida con código que ya está en el flake), y un flake que ya
guarda en Nix sus datos por máquina no debería tener que reescribirlos para adoptar
Ariadne.

Por eso el compilador acepta también un argumento `spec`: un attrset de Nix (o un
archivo que lo devuelva) con **el mismo árbol que los archivos**, `hosts.<H>`,
`users.<U>` (con `on.<H>`) y `sets.<S>`, y las mismas claves de marco, `take`,
`roles` y `from` (§13) incluidas. Hay un solo vocabulario en las dos fuentes, así
que no hay nada nuevo que aprender y todas las reglas de §4, §5 y §13 valen tal
cual. Una máquina, un usuario o un conjunto pueden vivir en cualquiera de las dos
fuentes o en ambas.

Una entrada de Nix y su archivo TOML son **el mismo nivel**, no dos capas. Si Nix
fuera una capa por encima o por debajo de TOML, el orden se volvería una regla
oculta sobre cuál «gana», y mover un valor de una fuente a otra cambiaría su
significado. En cambio se unen: las listas de nombres (`use`, `off`, `users`) y los
huecos `union` se suman, las tablas se unen clave a clave (un conjunto en `take`, un
rol, un hueco en `from`, un mapa `keys`), y un valor que las dos dan distinto (un hueco
`single`, la descripción de un conjunto, la misma clave de `take` o de un mapa `keys`)
es un error
(`source_conflict`), igual que dos conjuntos que no coinciden son un conflicto (§5).
Ninguna gana por posición.

El lado de Nix se comprueba como un archivo de su tipo, por separado, así que sus
errores se informan contra el atributo y la línea donde están escritos, no contra
un archivo TOML que quizá no exista. Cada valor conserva su origen (el archivo, o el
atributo y la línea de Nix), así que `explain` sigue diciendo de dónde salió. El
grafo dice qué fuentes se usan (`sources`), qué archivo y qué atributo forman cada
máquina, usuario y conjunto (`spec_files`) y qué da Nix a cada archivo
(`nix_spec`).

La CLI solo edita TOML: Nix es código, y reescribirlo con seguridad no es posible en
general. Una edición que cambiaría, repetiría o quitaría lo que decide Nix se
rechaza (`graph_from_nix`) señalando el atributo que hay que cambiar a mano; lo que
se suma (un elemento `union`, un nombre en `use`, una clave de un mapa `keys` que Nix
no da) se puede seguir añadiendo en TOML.

## 12. `legacy`: adoptar antes de migrar

Un flake que adopta Ariadne suele tener un cuerpo de módulos que ramifican por
máquina, leen `specialArgs` y rompen todas las reglas de §3. Migrarlo todo antes de
que algo funcione no es realista, y dejarlo fuera del compilador lo vuelve
invisible: el grafo describiría solo parte de cada máquina, y la parte que esconde
es la que más atención necesita.

Una primitiva **`legacy`** (heredada) envuelve esos módulos existentes: sus mitades
son el `nixos.nix` / `home.nix` de su directorio, o las rutas que da su declaración
(`nixos = ./config.nix;` en `hosts/desktop/default.nix`). Se monta **sin** las
reglas de visibilidad de §8 y sin el análisis de nombres, porque es justo lo que
todavía no puede cumplir, pero a cambio está:

- **listada**: es un nodo del grafo como cualquier otro (encendido por
  alcanzabilidad, se puede cortar, y un nodo heredado cortado no monta nada), y su
  entrada del catálogo tiene `kind: legacy` con los archivos de que está hecho;
- **contada**: su deuda son las líneas de código de esos archivos. Con la
  conformidad (§8), cada nodo heredado se anota bajo `[legacy]` en el archivo de
  pendientes, con su deuda, que solo puede bajar; sus archivos no necesitan entrada
  propia de pendientes;
- **acotada**: declara `legacyOf`, las máquinas en que se puede usar. Un nodo
  heredado es de una máquina a propósito: es el código propio de la máquina que
  todavía no se ha partido en primitivas generales y huecos, y no debe extenderse a
  otras máquinas como si fuera general. Encendido en cualquier otra, lo traiga
  quien lo traiga, es un error (`legacy_host`) en el archivo cuyo `use` lo trajo.

No tiene huecos ni nodos propios (error `legacy_shape`): no es una interfaz, solo un
contenedor de lo que aún no se ha diseñado. Es un tipo propio para que quien lea el
grafo sepa siempre qué partes siguen las reglas y cuáles no. El objetivo de cada
nodo heredado es desaparecer: sacar una primitiva de él baja su deuda.

Esto cubre también la configuración local de una sola máquina, que versiones
anteriores de este diseño dejaban fuera: hasta que se convierta en primitivas
generales, es un nodo heredado ligado a esa máquina. Un nodo heredado se puede usar
donde cualquier nodo, en un conjunto o en la parte de un rol (§13) incluidos;
`legacyOf` se comprueba contra cada máquina a la que llega.

## 13. Roles entre máquinas

Hay configuración que es una relación, no una propiedad de una máquina: un servidor
de syncplay y sus clientes, un servidor NFS y las máquinas que lo montan, una caché
y las máquinas que tiran de ella. El cliente necesita la dirección del servidor; el
servidor quizá necesita conocer a sus clientes. Escrito a mano, el nombre del
servidor se copia en cada cliente, que es la copia de valores que §4 prohíbe: mover
el servidor obliga a editar a todos, y nada avisa si dos máquinas creen ser el
servidor o si ninguna lo es.

Una relación pertenece a un ecosistema, así que vive **dentro del conjunto**: un
conjunto declara **roles** (`[roles.server]`), cada uno con su **parte**, lo que
reciben, además de lo común del conjunto, las máquinas que lo **toman**
(`[take] watch = "server"` en su `host.toml`). Un hueco **lee** su valor de quien
tiene un rol del mismo conjunto (`[from.viewer] port = { role = "server", slot =
"beacon.port" }`): el nombre de esa máquina, o un hueco suyo de alcance host. Mover
el servidor es cambiar una línea. La forma exacta y los errores están en SPEC §2.7.

Por qué así, y no de otra manera:

- **La lectura la declara el conjunto, no la primitiva.** La primitiva sigue siendo
  general (§3): no sabe de conjuntos ni de nombres de rol, y dos conjuntos pueden
  conectarla distinto. Lo que se lee es una capa más de conjunto: «el más cercano
  decide» (§5) y los desvíos (§6) valen tal cual; la máquina puede decidir otro
  valor.
- **La parte es un nodo debajo de su conjunto** (`watch/server`). Los cortes son por
  camino, como siempre (§4.2): quien corta el conjunto o la parte deja de tener el
  rol; quien corta un miembro de la parte corta solo ese miembro y conserva el rol.
  La parte solo añade; no corta.
- **Se lee la especificación de la otra máquina, no su configuración.** Cada máquina
  se construye sola: el valor sale de resolver el archivo de máquina del otro con
  sus conjuntos, sin evaluar su NixOS. Un hueco que escribe una lectura no puede
  leerlo a su vez otra (`role_chain`), así que no hay cadenas ni recursión.
- **Los roles son de las máquinas.** Un usuario no toma roles; lo que alcanza bajo un
  conjunto incluye las partes que su máquina tiene. Una máquina escrita solo en Nix
  (§11) tiene roles como cualquier otra, y todas las máquinas la ven.
- **Las mitades no ven los roles.** No hay una opción con quién tiene cada rol: lo
  que una mitad necesita le llega por un hueco, como todo (§8), así que ningún
  módulo puede ramificar según un rol.
- Un rol es de una sola máquina salvo que diga `many = true`; entonces se lee como
  lista (los clientes que un servidor deja entrar), que puede estar vacía, ordenada
  por nombre de máquina.

Los errores son los que antes escondía la memoria: un rol único que alguien lee y
ninguna máquina tiene (`role_missing`), un rol único que tienen dos máquinas
(`role_ambiguous`, que se informa a cada lector y a cada poseedor) y la lectura de
lo que escribe otra lectura (`role_chain`). El grafo dice quién tiene cada rol, por
conjunto y por máquina, y cada valor leído de un rol registra el rol y las máquinas
de que salió, así que `explain` lo muestra y el atlas puede dibujar estas aristas
entre máquinas como un tipo propio, distinto de las aristas de uso.

## 14. Operaciones: ediciones que viajan

Una persona edita la especificación en más de una máquina, y los archivos se
vuelven a encontrar por Git (nixctl los lleva). Una fusión por líneas no sabe nada
de la intención: dos líneas `attach` añadidas a la misma lista `use` son un
conflicto de texto, mientras que un `add x` aquí y un `remove x` allá se fusionan
limpiamente en un resultado que nadie pidió. Por eso cada edición de `spec` existe
también como **operación**, la edición misma y no su diff, en una forma que Ariadne
define y versiona (SPEC §1.6), y un commit lleva sus operaciones como trailers.

- **La operación es lo que se le dijo a `spec`, en forma canónica**, no una
  descripción del archivo resultante: una sola grafía por valor (el literal que
  escribe el editor) y la forma que lee `spec batch`, así que una operación se le
  puede volver a dar sin cambios. `v` permite sustituir el formato sin adivinar.
- **Reproducir es puro.** Aplicar una operación toca solo su archivo, con el mismo
  editor que usa `spec` y sin evaluar Nix: rápido, determinista y comprobable con
  pruebas de propiedades. Lo que necesita el grafo (nombres, alcances, la
  especificación en Nix, si el flake sigue compilando) lo comprueba `spec` cuando
  por fin se escriben los archivos.
- **Manual es un hecho, no una suposición.** Un commit es «manual» cuando reproducir
  sus operaciones sobre su padre no da sus archivos de especificación byte a byte.
  Entonces quien lo mueve sabe que debe llevar el diff y no las operaciones; si no
  es manual, las operaciones lo cuentan todo y se pueden reproducir en otro sitio.
- **La conmutación es de archivos.** Dos operaciones son independientes si tocan
  claves distintas o elementos distintos de una lista; iguales si significan lo
  mismo; un choque si su orden decide. Las capas (el archivo de un usuario frente al
  de ese usuario en una máquina) no chocan: ambas ediciones se quedan y decide el
  más cercano, como siempre (§5). Donde no es obvio (un valor entero frente a uno de
  sus elementos) la tabla dice choque: una falsa alarma cuesta una pregunta; una
  fusión equivocada en silencio cuesta una máquina rota.
- **Los mismos datos, no siempre los mismos bytes.** Las ediciones se escriben donde
  el editor pone las líneas nuevas (SPEC §1.5), así que dos inserciones
  independientes en un archivo quedan en el orden en que se hicieron. Se promete
  igualdad de datos, no de texto, porque el orden en que dos personas añadieron
  cosas a una lista no tiene significado que conservar.
- **Que un conjunto exista también es una clave.** Crear y borrar un conjunto
  (`new-set`, `rm-set`) son operaciones sobre el archivo mismo: chocan con cualquier
  otra edición de ese archivo, y borrar choca con cualquier edición en otro sitio que
  nombre el conjunto, porque una de las dos se niega en uno de los órdenes. Crear un
  conjunto y conectarlo en algún sitio son independientes para los archivos, pero la
  conexión **necesita** el conjunto; al reproducir se aparta una operación cuyo
  conjunto habría creado una creación apartada, en lugar de dejar que falle como un
  nodo que falta. Tomar y soltar un rol son elementos de una lista, como conectar.
- **El vocabulario crece sin versión nueva.** Las operaciones de conjuntos y roles se
  sumaron a las ocho primeras con `v: 1`, porque nada de lo que existía cambió de
  significado: un lector antiguo no las conoce y llama manual a ese commit, lo que
  solo quiere decir que lleva el diff en lugar de las operaciones. Una versión se
  gasta en un cambio de significado, nunca en una palabra nueva.
- **Rebasar las operaciones, no el texto.** Cuando las ediciones de una máquina se
  encuentran con lo que ha llegado, `spec replay --onto REV` aplica sus operaciones
  una a una a los archivos de REV en lugar de fusionar líneas. Una operación cuyo
  efecto ya está, está hecha; una que choca con una que ha llegado se aparta para que
  decida una persona (y también una posterior que dependa de ella), y el resto pasa:
  una pregunta no detiene a las demás. Si el resultado sigue compilando se pregunta
  una vez, al final, al compilador, en una copia limpia de REV, y la copia principal
  solo se escribe donde sigue siendo la de REV.

## 15. Qué hace un cambio

Aplicar cambios de otro (lo que llega de otra máquina, una rama) es donde la memoria
fallaba: una línea en un conjunto parece inofensiva y quita un programa de tres
máquinas, o mueve un servidor. El grafo ya dice de qué está hecha cada máquina;
comparar dos grafos dice qué les hace un cambio, antes de aplicarlo.

- **Comparar grafos, no archivos.** Un diff de los archivos de especificación enseña
  líneas; el grafo enseña consecuencias (un nodo al que ya no se llega, un valor que
  decide otra capa, un rol que se mueve, un error que aparece). Por eso `ariadne diff`
  recibe dos documentos de grafo y es una función pura de ellos (SPEC §1.7): se prueba
  sin Nix y lo puede usar cualquier herramienta que tenga los dos.
- **Por destino, y luego agrupado.** Cada máquina y cada usuario en ella es un
  destino, porque es lo que se construye. El texto resume por lo que cambia («quita
  ghostty en desktop y laptop») antes de los detalles, porque la primera pregunta es a
  quién afecta.
- **El porqué, a cada lado.** Un nodo que se apaga viene con el camino que llegaba a
  él y el archivo que ahora lo corta; un valor, con la capa que lo decidía antes y la
  que lo decide después (§5), así que la respuesta a «por qué cambió» está en la
  salida y no en otro `explain`.
- **Simétrico por construcción.** Intercambiar los dos grafos intercambia cada par y
  nada más, lo que las pruebas comprueban con cambios al azar; una asimetría querría
  decir que el diff cuenta solo un lado.
- **Revisiones, no archivos a mano.** `diff REV1 [REV2]` evalúa cada revisión en un
  worktree temporal (la maquinaria que ya tenía `spec --base`) y guarda su grafo en una
  caché por commit y `flake.lock`: el grafo de un commit no cambia, así que preguntar
  dos veces cuesta una evaluación. El árbol de trabajo nunca se guarda; es lo que se
  está editando.

## 16. Hasta dónde llega una edición

Una línea en un conjunto compartido es una edición para quien la escribe y un cambio
en cada máquina que usa el conjunto. Quien está en una máquina suele querer decir
«aquí»; el archivo dice «en todas». `spec` dice qué destinos cambia una edición antes
de escribirla, y ofrece la edición que cambiaría solo uno de ellos.

- **Decide el compilador, no una copia suya.** Lo que cambia una edición se calcula
  evaluando el grafo con la edición, en una copia de trabajo aparte, y comparando los
  dos grafos (§15). Una segunda implementación en Python de la alcanzabilidad y de «el
  más cercano decide» se separaría del compilador la primera vez que cambiara uno de
  los dos, y un aviso que a veces se equivoca es peor que ninguno: se aprende a
  ignorarlo.
- **Las conjeturas solo proponen.** Ofrecer una alternativa es encontrar una edición, y
  eso el grafo solo no lo da; un modelo pequeño de la alcanzabilidad propone cortes y
  descarta los que ya sabe que llegan demasiado lejos. Nada de lo que dice llega al
  usuario sin comprobar: cada alternativa se evalúa también y se queda solo si cambia
  su destino exactamente como la edición amplia lo cambia allí, y nada más. Un modelo
  que se desvía cuesta una alternativa que falta, nunca una equivocada.
- **Pagar por lo que se pide.** Cada evaluación es un `nix eval`. Solo se miran las
  ediciones que estrechan archivos compartidos; la comprobación que `--yes` hace de
  todos modos sirve como evaluación de la edición; las alternativas de máquinas
  distintas se comprueban juntas (el archivo propio de una máquina solo llega a esa
  máquina); `--here` comprueba solo la que puede usar quien pregunta.
- **Avisa, no prohíbe.** A veces cambiar todas las máquinas es justo lo que se quiere.
  El aviso viene con el diff y `--yes` sigue escribiendo; el front end (nixctl) decide
  si pregunta.

## 17. Un dueño por orden

nixctl empezó siendo la casa de todo esto y sigue siendo su fachada: `nixctl graph`,
`nixctl spec`… Una lista en nixctl de «las órdenes que son de Ariadne» se quedaría
vieja con la primera orden que Ariadne añadiera, y un argumento que nixctl volviera a
interpretar se comportaría distinto que el mismo argumento dado a `ariadne`. Así que
Ariadne dice lo que es suyo (`ariadne commands`), y nixctl reenvía esas órdenes tal
cual, con los argumentos, la salida y el código de salida intactos. Cada orden tiene un
dueño y un comportamiento, se llame con el nombre que se llame.

## 18. Desconectar no es borrar

Lo que se deja de usar sale de `use` y su código se queda: su directorio, su entrada en el
catálogo, su declaración. Así vuelve con una línea, y la configuración que costó afinar no se
pierde. El compilador ya lo permitía sin decir nada, y ahí estaba el problema: desde fuera,
**una decisión y un olvido son idénticos**. Un nodo que nadie usa puede ser algo que se apagó
a propósito el mes pasado o algo que se quedó colgando hace un año, y no había forma de
preguntarlo.

Por eso la desconexión se **declara**, en `[disconnected]` del mismo archivo donde viven
`[pending]` y `[legacy]`. `since` es la fecha en que se anotó la decisión: algo que nunca
llegó a usarse no tiene «fecha en que dejó de usarse», y lo que el reloj necesita es una
fecha comprobable.

```toml
[disconnected]
mullvad = { since = "2026-12-26", why = "sustituida por mullvad-browser" }
```

Y por eso hay un verbo que las lista, `ariadne disconnected`: lo que se guarda para
reutilizar hay que poder encontrarlo, o el motivo de no borrarlo se pierde igual. `check`
sugiere `unused_node` solo para las que nadie declaró, así que el aviso no pelea contra el
principio: avisa de los olvidos, no de las decisiones. Y comprueba las dos formas en que
estas notas se pudren: una que nombre un nodo **que sí se usa** (`stale_disconnected`) y una
que nombre algo que el catálogo no tiene (`unknown_disconnected`).

El mismo razonamiento vale para `[pending]` (§8): una entrada lleva `since`, y `check`
imprime su edad. Un recuento solo se lee como una nota —«1 pendiente, deuda 0» parece
terminado— y una entrada estuvo así 157 días. Su deuda era 0 y era verdad: la deuda cuenta
cuántas veces el archivo nombra un equipo o un usuario, y su problema no era ese, era estar
fuera del grafo. Una métrica que no aplica no da cero, pero lo parece. El reloj no opina:
dice cuánto lleva.
