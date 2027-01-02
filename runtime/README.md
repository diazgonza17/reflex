# Evaluaciones con agentes en Windows

Interfaz experimental, separada del motor offline. Tiene un comando para correr las evaluaciones de un proyecto, otro para preguntas reservadas y las piezas que usan.

## Correr las evaluaciones de un proyecto

El proyecto tiene un `suite.json` con sus versiones fijas, el modelo y sus casos. No necesita un lanzador propio. Desde la carpeta que contiene los repositorios:

```bash
python -I -S -B reflex/runtime/suite.py news proyecto/evals/suite.json
python -I -S -B reflex/runtime/suite.py plan proyecto/evals/suite.json --client "$CLIENT"
python -I -S -B reflex/runtime/suite.py run proyecto/evals/suite.json --client "$CLIENT" --quota cuota.json --approved "$PLAN"
python -I -S -B reflex/runtime/suite.py show proyecto/evals/suite.json --client "$CLIENT" --case ID
python -I -S -B reflex/runtime/suite.py grade proyecto/evals/suite.json --client "$CLIENT" --case ID
```

| Acción | Qué hace |
|---|---|
| `news` | Trae lo último publicado, sin tocar la carpeta de trabajo, y avisa qué fuentes o código cambiaron y si la tarea parece hecha. |
| `plan` | Muestra casos, tiempos y el identificador que hay que aprobar. No inicia nada. |
| `check` | Controla cliente, sesión y cuota con el primer caso sin usar. |
| `run` | Corre en orden los casos sin usar. Se detiene ante el primer bloqueo, o antes del caso siguiente si queda menos cuota que `min_remaining_pct`. Con otra lectura de cuota sigue donde quedó. |
| `status`, `show` | Muestran los casos usados, y la respuesta con sus cambios. |
| `grade` | Corre las comprobaciones del proyecto en copias aparte. Ejecuta código que escribió el agente, así que primero hay que leer el cambio. |
| `resume` | Registra una autorización nueva para seguir después de un caso bloqueado. |

- Las copias salen de Git, en las versiones de `repos`. Las claves son `.` para el propio repositorio o el nombre de una carpeta hermana. Lo que haya sin publicar en la carpeta de trabajo no entra.
- Cada elemento de `sets` nombra con `folders` las carpetas de casos del [formato común](#formato-de-un-caso), por ejemplo `cases/*`, y puede dar valores comunes. Una carpeta nueva entra sola.
- También puede nombrar con `file` un archivo con uno o varios casos en formato libre, sin control. Ahí un caso tiene `id`, `prompt` o `prompt_file`, `seconds`, `files` (patrones, con `!` para excluir), `sources` (partes de un documento por título, ítem o fila) y `editable` (lista exacta de archivos). Los criterios se quedan en el proyecto y nunca viajan.
- `checks` fija el comando de prueba y, para cada corrida, qué cambios del agente se aplican y si tiene que pasar o fallar. `checks.files` suma archivos que solo necesitan las pruebas. `checks.link` enlaza las dependencias ya instaladas, sin copiarlas.
- Un caso puede usar otra versión de un repositorio con su propio `repos`. Las demás salen de la suite.
- Un cambio en los casos, las versiones o el comando cambia el identificador. Otra vuelta de lo mismo usa `--round` y otra aprobación. Un caso terminado espera el juicio de una persona.
- [Guitracker](https://github.com/diazgonza17/guitracker/tree/main/evals) tiene un ejemplo. Probar con `python -I -S -B runtime/test_suite.py`, sin cuentas ni modelos.

### Corregir una vuelta

`review.py` corrige las respuestas terminadas en otras sesiones, que solo leen. Usa el modelo de la suite. Son una sesión para todas las preguntas y una por cada caso con archivos editables.

```bash
python -I -S -B reflex/runtime/review.py checks proyecto/evals/suite.json --round 1
python -I -S -B reflex/runtime/review.py plan proyecto/evals/suite.json --round 1 --client "$CLIENT"
python -I -S -B reflex/runtime/review.py run proyecto/evals/suite.json --round 1 --client "$CLIENT" --quota cuota.json --approved "$PLAN"
python -I -S -B reflex/runtime/review.py report proyecto/evals/suite.json --round 1
python -I -S -B reflex/runtime/review.py reveal proyecto/evals/suite.json --round 1
```

| Acción | Qué hace |
|---|---|
| `checks` | Corre las comprobaciones de todos los casos de código y guarda el resultado. Ejecuta código que escribió el agente, así que primero hay que leer los cambios con `show` |
| `plan` | Muestra las sesiones y el identificador que hay que aprobar. No inicia nada |
| `run` | Corre las sesiones del corrector. No repite una terminada |
| `report` | Escribe `sample.md` y `review.md` en `~/.reflex/reviews/` |
| `reveal` | Muestra lo que puso el corrector en la muestra. Se usa después de que corrigió la persona |

- El corrector recibe la consigna, los criterios, la respuesta esperada, lo que hizo el agente, el resultado de las pruebas y los mismos documentos. No recibe corridas anteriores.
- Por criterio responde `cumple`, `no cumple` o `no comprobable`, que es lo que hay que mirar en pantalla. Si cumple, copia la frase, la línea o el nombre de la prueba que lo demuestra. Si el script no lo encuentra, el criterio queda `dudoso`. También queda dudoso el caso que el corrector aprueba con una prueba que no salió como se esperaba.
- Un criterio que pide que algo no pase no tiene frase que copiar. El corrector explica qué revisó y el informe lo marca aparte.
- `sample.md` tiene una pregunta y un caso de código, sin la nota del corrector. Se eligen antes de conocer el resultado, así la persona no sabe si aprobaron. `review.md` tiene todo lo demás que no aprobó.
- `--answers` sirve para una vuelta cuyos casos tenían otro nombre.

### Formato de un caso

Es el mismo para preguntas y para código. `cases.py` lo controla en todas las acciones y se detiene si algo no cumple. Cada caso es una carpeta con su `id` como nombre. El nombre dice el área y el tema, sin adelantar la respuesta.

| Archivo | Cuándo va |
|---|---|
| `task.md` | Siempre. Es la consigna, lo único del caso que recibe el agente junto con sus archivos |
| `case.json` | Siempre |
| `prueba-oculta.txt` | Si el resultado se puede comprobar con código y la consigna fija los nombres que usa la prueba. Comprueba solo lo que pide la consigna, pasa con el cambio y falla con el error |
| `error-simulado.txt` | Solo si el error no se puede probar sobre el código original, que sale de Git. Hace fallar la prueba oculta |

Ningún otro archivo. En `checks`, `add` los nombra sin ruta.

| Campo | Qué es |
|---|---|
| `id`, `version` | `version` sube si cambian la consigna, los criterios o los archivos que recibe. Solo se comparan resultados de la misma versión |
| `estado` | `vigente` o `archivado`. Uno archivado no corre ni se controla |
| `mide` | Una frase |
| `cwd`, `files` | Dónde arranca el agente y qué archivos recibe. `files` puede venir de la suite |
| `criterios` | Cada uno con nombre. Todos tienen que salir de la consigna o de una regla que el agente recibe |
| `falla_si` | Qué desaprueba aunque se cumpla lo demás |
| `vigila` | Qué avisa `news`, con `sources`, `code` y `pending`. Si el caso queda fijo a propósito, `fijo` con el motivo |
| `editable`, `checks` | Opcionales. Qué puede cambiar y cómo se comprueba. Con los dos, el agente puede [correr pruebas](#correr-pruebas-durante-una-evaluación) |
| `respuesta`, `fuentes` | Opcionales. La respuesta esperada de una pregunta y en qué se apoya |
| `repos`, `sources`, `seconds` | Opcionales. Otra versión del código, partes de documentos que recibe y tiempo propio |
| `observar` | Opcional. Se anota y no desaprueba |
| `no_cuenta` | Opcional. Qué no se tiene en cuenta al corregir |

Las corridas van en un `corridas.json` por proyecto, al lado de `suite.json`, y no dentro del caso, porque anotar un resultado cambiaría el identificador del plan. Lo completa quien corrige. Reflex no lo lee.

```json
[{"fecha": "2026-01-31", "vuelta": 1, "contexto": "", "modelo": "", "esfuerzo": "", "repos": {},
  "corrigio": "", "valido": "", "muestra": {"casos": ["area-tema"], "criterios": 4, "coincidieron": 4},
  "casos": {"area-tema": {"version": 1, "paso": false, "cumplio": "3 de 4", "falto": ["nombre-del-criterio"]}}}]
```

`muestra` dice en cuántos criterios coincidieron la persona y el corrector. Si no coinciden, vale lo que puso la persona.

Un caso es de regresión si aprobó las dos últimas vueltas. No se anota aparte.

### Preguntas reservadas

`reserved.py` encadena un autor que escribe preguntas, un revisor, un participante por pregunta y un corrector. En pantalla solo muestra pasos y resultados por criterio, así quien mejora la documentación no ve las preguntas. El proyecto declara en `reserved` la guía con criterios e instrucciones, los documentos y los tiempos. Las preguntas ya usadas son los casos en carpetas que tienen `respuesta`, o las de un archivo si declara `used`.

```bash
python -I -S -B reflex/runtime/reserved.py plan proyecto/evals/suite.json --batch NOMBRE --revision COMMIT --client "$CLIENT" --private CARPETA
```

La carpeta privada tiene que estar fuera del repositorio. `run` pide `--approved` y `--quota`, no repite pasos y deja `revision.md` para la revisión humana.

## Qué usa cada recorrido

| Recorrido | Piezas |
|---|---|
| Correr con Claude | `suite.py`, `cases.py`, `sources.py`, `launch.py`, `providers.py`, `guides.py`, `record.py`, `capture.py` |
| Pruebas durante el trabajo | `run_tests.py` y `claude_tests.py` |
| Corregir | `review.py`, `suite.py`, `run_tests.py` y las de correr con Claude |
| Preguntas reservadas | `reserved.py` y las de correr con Claude |
| Solo Codex | `client.py`, `quota.py` y `probe.py`. `providers.py` también los carga para Claude |

## Diagnóstico opcional de procesos

En Windows con Python 3.12 y el cliente nativo de Codex, desde la raíz de Reflex:

```bash
python -I -S -B runtime/test_capture.py
python -I -S -B runtime/probe.py
```

El primer comando usa procesos de Python con eventos ficticios y límites de tiempo y bytes. La captura conserva mensajes, cambios y uso informado mientras dura la prueba. Los archivos temporales se eliminan al terminar. La captura sola no aísla al proceso.

El segundo requiere un ejecutable de confianza en PATH o `--codex` con su ruta absoluta. Comprueba dos perfiles temporales de MXC y sus permisos efectivos con las herramientas de diagnóstico del cliente. Abre una conexión TCP de control a pypi.org:443 fuera del aislamiento. Dentro comprueba que el mismo destino queda bloqueado, que el evaluador queda fuera del alcance de lectura de un hijo y que solo se permite modificar README.md en el perfil de edición, además del espacio temporal. Usa archivos ficticios y un CODEX_HOME temporal. Una falla del control de conectividad impide confirmar el bloqueo.

Ningún comando inicia un modelo. El resultado cubre el proceso de shell probado. No certifica herramientas directas de un agente, autenticación, cuotas ni ejecución de campañas. La interfaz offline v0.1.1 funciona sin estos diagnósticos.

## Cliente de Codex

Los diagnósticos anteriores funcionan sin cuenta. Para una campaña autorizada, usar un perfil propio en `%LOCALAPPDATA%/Reflex/codex`. Desde un checkout de confianza en Windows, usar `python -I -S -B runtime/client.py login` en Git Bash y completar la página oficial. Si el ejecutable nativo no está en PATH, indicar su ruta absoluta de Windows con `--codex`. Los comandos `status` y `quota` consultan respectivamente la sesión local y el saldo de cuenta. No copiar credenciales. El perfil debe quedar fuera de Git.

- Los límites de segundos y bytes se aplican al proceso. Tokens y cuotas se observan entre intentos. La última ejecución puede superar el umbral. El saldo refleja toda la cuenta. La ausencia de ambas ventanas verificables bloquea el inicio.

## Lanzador de varios proveedores

`launch.py`, `providers.py` y `record.py` ejecutan una secuencia fija de intentos con Codex y Claude, de a uno. `suite.py` y `reserved.py` los usan, y también se pueden llamar desde un adaptador propio. `capture.py`, `probe.py`, `quota.py` y `client.py` conservan su contenido para quienes los fijan por huella. Probar con `python -I -S -B runtime/test_launch.py`, sin cuentas, red ni modelos. Las pruebas del lanzador requieren Windows.

| Función | Qué hace |
|---|---|
| `plan` | Congela casos, orden, tiempos, clientes, límites y huellas del runtime. No autoriza. |
| `dispatch("check", …)` | Prepara la copia y consulta el cliente, la sesión y la cuota. No ocupa el turno. |
| `dispatch("run", …)` | Exige la huella aprobada y el recibo de liberación anterior. Ocupa el turno antes de iniciar el cliente. |
| `verify`, `status` | Repiten el resumen desde la evidencia y muestran los turnos usados. |
| `attach` | Copia una vez archivos originales después del sellado, con huella y tamaño en píxeles. |
| `release` | Registra seguir o detener, con responsable y motivo. Tras un bloqueo exige una nueva autorización. |
| `recover` | Sella como interrumpido un turno que quedó abierto. No lo libera para repetir. |
| `outbox` | Entrega los archivos cambiados de un intento sin bloqueos para verificarlos en otra copia. |

- Un turno usado no se repite. Tiempo, bytes, alcance, eventos desconocidos, herramientas inesperadas, uso de crédito extra o pérdida del observador bloquean. `needs_review` significa que se puede revisar, no que el resultado sea correcto.
- El observador registra cambios consumados, incluso revertidos. No ve intentos denegados de procesos hijos ni atribuye autores. `trace_complete` queda siempre en null.
- Codex usa el perfil MXC de `probe.py`. Claude corre con `--restricted` y solo herramientas de archivos, porque el cliente revisado (2.1.354) informa que su aislamiento de Windows no está disponible. Ese alcance lo aplica el cliente, no el sistema operativo. Validarlo con archivos ficticios antes de confiar en él.
- Claude recibe siempre el `CLAUDE.md` de la carpeta donde arranca, y con él lo que importe. `--restricted` apaga esa carga, así que el lanzador suma la misma carpeta con `--add-dir` y `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1`. Las guías de carpetas hermanas quedan excluidas, como en una sesión normal. Un proyecto con `AGENTS.md` necesita un `CLAUDE.md` con la línea `@AGENTS.md`.
- `guides.py` lo comprueba en `check` y antes de ocupar cada turno. Ejecuta el cliente contra un servidor local que lee el pedido y responde con un error, sin cuenta, cuota ni modelo. `guides_not_loaded` indica una guía que no llegó completa y `guides_outside_start_folder` que las guías quedaron fuera de la carpeta de arranque (`cwd` del caso). Si no hay guías, sigue. Las corridas anteriores al 29/12/2026 no las cargaron. No cubre las guías de subcarpetas ni a Codex.
- Claude necesita un `CLAUDE_CONFIG_DIR` propio con sesión iniciada por su titular. `--bare` no sirve con suscripción. Las claves de API no pasan al proceso. No hay una consulta de cuota documentada, por eso se usa `manual_quota` con una lectura de menos de 15 minutos para empezar. Después, `suite.py`, `review.py` y `reserved.py` usan lo que informó cada sesión al terminar (`margin.py`). Si una sesión no informa las dos ventanas, la siguiente no empieza sin otra lectura manual. Una sesión en curso no se corta, así que puede pasar el mínimo.
- Los adaptadores se escribieron con la ayuda y la documentación de los clientes. Claude 2.1.354 completó una secuencia real de cinco turnos. Codex todavía no se probó en este lanzador. Un formato nuevo bloquea el intento.
- Ejecutar el supervisor desde una terminal común. Una aplicación empaquetada puede ver otra copia de `%LOCALAPPDATA%`. Con Codex 0.167.0-alpha.3.2, `codex debug prompt-input` quedó colgado al azar en 7 de 30 llamadas, sin salida y sin causa identificada. El lanzador repite hasta cuatro veces solo esos controles previos. Una ejecución nunca se repite. Falta saber si `codex exec` puede colgarse igual, y en ese caso el turno se consume por tiempo.

## Correr pruebas durante una evaluación

`run_tests.py` le da al agente una sola acción, `run_tests`, sin argumentos. Es un servidor MCP local que vive mientras dura el intento. El comando y el tiempo máximo (hasta 100 segundos) salen de `checks` en un caso en carpeta. En el formato libre los fija el proyecto en un JSON con `command` y `seconds`. Cualquier proveedor recibe la misma acción y la misma respuesta. Probar con `python -I -S -B runtime/test_run_tests.py`.

- Cada llamada copia la carpeta del agente y corre ahí. Los archivos que generan las pruebas no cuentan como cambios.
- En un caso en carpeta enlaza las dependencias instaladas y suma los archivos de `checks.files`, que salen de Git. No nombra la prueba oculta. La copia va en `~/.reflex`, fuera de AppData.
- No aísla. Las pruebas ejecutan código que el agente pudo editar, con los permisos del usuario. No reciben variables con credenciales y su perfil de usuario apunta a una carpeta vacía. Usarlo solo con casos propios y revisar el resultado.
- `claude_tests.py` agrega la acción al adaptador de Claude sin editar `providers.py`. Mantiene bloqueada la consola. Si el servidor no se conecta, el intento queda bloqueado.
- La huella de `launch.py` no cubre estos módulos ni `sources.py`. El adaptador del proyecto debe incluir `claude_tests.fingerprint(...)` en el `contract` del plan.
- No está conectado a Codex, que ya puede correr pruebas en su terminal. Sumarlo solo si un proyecto lo necesita.
- Claude 2.1.354 lo usó en un intento real el 23/12/2026. El cliente se conectó, llamó a la acción una vez y no hubo eventos desconocidos. Las pruebas pasaron en esa llamada, así que falta ver a un agente corregir a partir de un fallo.
