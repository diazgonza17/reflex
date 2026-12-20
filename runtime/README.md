# Diagnóstico opcional de procesos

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
