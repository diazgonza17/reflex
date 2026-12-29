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
| `run` | Corre en orden los casos sin usar. Se detiene ante el primer bloqueo. Con otra lectura de cuota sigue donde quedó. |
| `status`, `show` | Muestran los casos usados, y la respuesta con sus cambios. |
| `grade` | Corre las comprobaciones del proyecto en copias aparte. Ejecuta código que escribió el agente, así que primero hay que leer el cambio. |
| `resume` | Registra una autorización nueva para seguir después de un caso bloqueado. |

- Las copias salen de Git, en las versiones de `repos`. Las claves son `.` para el propio repositorio o el nombre de una carpeta hermana. Lo que haya sin publicar en la carpeta de trabajo no entra.
- Cada elemento de `sets` nombra un archivo con uno o varios casos y puede dar valores comunes. Un caso tiene `id`, `prompt` o `prompt_file`, `seconds`, `files` (patrones, con `!` para excluir), `sources` (partes de un documento por título, ítem o fila) y `editable` (lista exacta de archivos). Los criterios se quedan en el proyecto y nunca viajan.
- `checks` fija el comando de prueba y, para cada corrida, qué cambios del agente se aplican y si tiene que pasar o fallar. `checks.files` suma archivos que solo necesitan las pruebas. `checks.link` enlaza las dependencias ya instaladas, sin copiarlas.
- Un cambio en los casos, las versiones o el comando cambia el identificador. Otra vuelta de lo mismo usa `--round` y otra aprobación. Un caso terminado espera el juicio de una persona.
- [Guitracker](https://github.com/diazgonza17/guitracker/tree/main/evals) tiene un ejemplo. Probar con `python -I -S -B runtime/test_suite.py`, sin cuentas ni modelos.

### Preguntas reservadas

`reserved.py` encadena un autor que escribe preguntas, un revisor, un participante por pregunta y un corrector. En pantalla solo muestra pasos y resultados por criterio, así quien mejora la documentación no ve las preguntas. El proyecto declara en `reserved` la guía con criterios e instrucciones, las preguntas ya usadas, los documentos y los tiempos.

```bash
python -I -S -B reflex/runtime/reserved.py plan proyecto/evals/suite.json --batch NOMBRE --revision COMMIT --client "$CLIENT" --private CARPETA
```

La carpeta privada tiene que estar fuera del repositorio. `run` pide `--approved` y `--quota`, no repite pasos y deja `revision.md` para la revisión humana.

## Diagnóstico opcional de procesos

En Windows con Python 3.12 y el cliente nativo de Codex, desde la raíz de Reflex:

```bash
python -I -S -B runtime/test_capture.py
python -I -S -B runtime/probe.py
```

El primer comando usa procesos de Python con eventos ficticios y límites de tiempo y bytes. La captura conserva mensajes, cambios y uso informado mientras dura la prueba. Los archivos temporales se eliminan al terminar. La captura sola no aísla al proceso.

El segundo requiere un ejecutable de confianza en PATH o `--codex` con su ruta absoluta. Comprueba dos perfiles temporales de MXC y sus permisos efectivos con las herramientas de diagnóstico del cliente. Abre una conexión TCP de control a pypi.org:443 fuera del aislamiento. Dentro comprueba que el mismo destino queda bloqueado, que el evaluador queda fuera del alcance de lectura de un hijo y que solo se permite modificar README.md en el perfil de edición, además del espacio temporal. Usa archivos ficticios y un CODEX_HOME temporal. Una falla del control de conectividad impide confirmar el bloqueo.

Ningún comando inicia un modelo. El resultado cubre el proceso de shell probado. No certifica herramientas directas de un agente, autenticación, cuotas ni ejecución de campañas. La interfaz offline v0.1.1 funciona sin estos diagnósticos.

## Cliente y ensayos experimentales

Los diagnósticos anteriores funcionan sin cuenta. Para una campaña autorizada, usar un perfil propio en `%LOCALAPPDATA%/Reflex/codex`. Desde un checkout de confianza en Windows, usar `python -I -S -B runtime/client.py login` en Git Bash y completar la página oficial. Si el ejecutable nativo no está en PATH, indicar su ruta absoluta de Windows con `--codex`. Los comandos `status` y `quota` consultan respectivamente la sesión local y el saldo de cuenta. No copiar credenciales. El perfil debe quedar fuera de Git.

El adaptador del proyecto llama a `trial.py`. Ejecutar `python -I -S -B runtime/test_trial.py` para probar el supervisor con un proveedor simulado. Revisar el adaptador, sus fuentes y el motor antes de usarlos. Una huella identifica la versión, no sustituye autorización humana ni garantiza la confianza en su autor.

- Planificar y comprobar cada perfil antes de aprobar. El perfil en vivo tiene solo lectura o permite editar README.md dentro de una copia temporal. El control sintético de shell y el contexto de permisos no demuestran por sí solos el comportamiento de herramientas directas.
- Cada invocación en vivo consume una única posición antes de iniciar Codex. Un fallo no libera esa posición. No ejecutar en paralelo. La segunda necesita el recibo devuelto por la primera y revisión de los resultados. El supervisor bloquea cambios de alcance y errores de captura. El juicio semántico queda a cargo del revisor.
- Guardar el recibo fuera de la carpeta de evidencias para verificar después. Es una huella de integridad, no una firma. Las capturas privadas quedan bajo `%LOCALAPPDATA%/Reflex/trials` y pueden contener datos sensibles. No publicar. Si el proceso se interrumpe antes de sellar, conservar el intento incompleto para revisión.
- Los límites de segundos y bytes se aplican al proceso. Tokens y cuotas se observan entre intentos. La última ejecución puede superar el umbral. El saldo refleja toda la cuenta. La ausencia de ambas ventanas verificables bloquea el inicio.

## Lanzador de varios proveedores

`launch.py`, `providers.py` y `record.py` ejecutan una secuencia fija de intentos con Codex y Claude, de a uno. `suite.py` y `reserved.py` los usan, y también se pueden llamar desde un adaptador propio. `trial.py` y los demás módulos conservan su contenido para quienes los fijan por huella. Probar con `python -I -S -B runtime/test_launch.py`, sin cuentas, red ni modelos. Las pruebas del lanzador requieren Windows.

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
- Claude necesita un `CLAUDE_CONFIG_DIR` propio con sesión iniciada por su titular. `--bare` no sirve con suscripción. Las claves de API no pasan al proceso. No hay una consulta de cuota documentada, por eso se usa `manual_quota` con una lectura de menos de 15 minutos.
- Los adaptadores se escribieron con la ayuda y la documentación de los clientes. Claude 2.1.354 completó una secuencia real de cinco turnos. Codex todavía no se probó en este lanzador. Un formato nuevo bloquea el intento.
- Ejecutar el supervisor desde una terminal común. Una aplicación empaquetada puede ver otra copia de `%LOCALAPPDATA%`. Con Codex 0.167.0-alpha.3.2, `codex debug prompt-input` quedó colgado al azar en 7 de 30 llamadas, sin salida y sin causa identificada. El lanzador repite hasta cuatro veces solo esos controles previos. Una ejecución nunca se repite. Falta saber si `codex exec` puede colgarse igual, y en ese caso el turno se consume por tiempo.

## Correr pruebas durante una evaluación

`run_tests.py` le da al agente una sola acción, `run_tests`, sin argumentos. Es un servidor MCP local que vive mientras dura el intento. El comando y el tiempo máximo (hasta 100 segundos) los fija el proyecto en un JSON con `command` y `seconds`. Cualquier proveedor recibe la misma acción y la misma respuesta. Probar con `python -I -S -B runtime/test_run_tests.py`.

- Cada llamada copia la carpeta del agente y corre ahí. Los archivos que generan las pruebas no cuentan como cambios.
- No aísla. Las pruebas ejecutan código que el agente pudo editar, con los permisos del usuario. No reciben variables con credenciales y su perfil de usuario apunta a una carpeta vacía. Usarlo solo con casos propios y revisar el resultado.
- `claude_tests.py` agrega la acción al adaptador de Claude sin editar `providers.py`. Mantiene bloqueada la consola. Si el servidor no se conecta, el intento queda bloqueado.
- La huella de `launch.py` no cubre estos dos módulos. El adaptador del proyecto debe incluir `claude_tests.fingerprint(...)` en el `contract` del plan.
- No está conectado a Codex, que ya puede correr pruebas en su terminal. Sumarlo solo si un proyecto lo necesita.
- Claude 2.1.354 lo usó en un intento real el 23/12/2026. El cliente se conectó, llamó a la acción una vez y no hubo eventos desconocidos. Las pruebas pasaron en esa llamada, así que falta ver a un agente corregir a partir de un fallo.
