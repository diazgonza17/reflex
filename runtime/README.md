# Diagnóstico opcional de procesos

En Windows con Python 3.12 y el cliente nativo de Codex, desde la raíz de Reflex:

```bash
python -I -S -B runtime/test_capture.py
python -I -S -B runtime/probe.py
```

El primer comando usa procesos de Python con eventos ficticios y límites de tiempo y bytes. La captura conserva mensajes, cambios y uso informado mientras dura la prueba. Los archivos temporales se eliminan al terminar. La captura sola no aísla al proceso.

El segundo requiere un ejecutable de confianza en PATH o `--codex` con su ruta absoluta. Comprueba dos perfiles temporales de MXC y sus permisos efectivos con las herramientas de diagnóstico del cliente. Abre una conexión TCP de control a pypi.org:443 fuera del aislamiento. Dentro comprueba que el mismo destino queda bloqueado, que el evaluador queda fuera del alcance de lectura de un hijo y que solo se permite modificar README.md en el perfil de edición, además del espacio temporal. Usa archivos ficticios y un CODEX_HOME temporal. Una falla del control de conectividad impide confirmar el bloqueo.

Ningún comando inicia un modelo. El resultado cubre el proceso de shell probado. No certifica herramientas directas de un agente, autenticación, cuotas ni ejecución de campañas. La interfaz offline v0.1.1 funciona sin estos diagnósticos.
