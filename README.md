# Reflex

Herramientas para evaluar cómo trabajan los agentes sobre un proyecto. Cada proyecto conserva sus casos y criterios, y Reflex aporta la forma de correrlos y compararlos. No instalar el paquete homónimo de PyPI.

| Parte | Para qué | Necesita |
|---|---|---|
| Motor offline, en esta página | Planificar comparaciones de documentación y resumir resultados ya revisados | Python 3.12. Sin cuentas ni servicios externos |
| [Evaluaciones con agentes](runtime/README.md#correr-las-evaluaciones-de-un-proyecto), experimental | Correr los casos de un proyecto con Claude, sobre versiones fijas | Windows, una suscripción de Claude y una autorización por tanda |

## Motor offline

Desde el checkout de Reflex con Python 3.12, ejecutar `python -I -S -B . doctor`. Desde un proyecto vecino usar `python -I -S -B ../reflex doctor`. Para leer un plan desde stdin usar `-` en lugar de su ruta. El código de salida 2 indica entrada inválida. Los comandos no generan historial, no acceden a cuentas y no ejecutan agentes. Un plan nunca autoriza una campaña.

| Operación | Salida |
|---|---|
| `doctor` | Capacidades del proceso offline. No verifica autenticación ni aislamiento del proveedor. |
| `list plan.json` | Casos declarados del plan validado. |
| `plan plan.json` | Identidad del plan y orden de intentos A/B alternado por repetición. |
| `compare plan.json rows.json` | Totales de entrada incluida caché, aciertos, éxito al menos una vez y en todas, ahorro y señal orientativa. |

Una respuesta JSON por stdout. Salida 2 ante entrada inválida. Nunca crea informes ni ejecuta modelos. El supervisor interpreta la señal y mantiene la evidencia aparte. Estas cuatro operaciones son exclusivamente offline.

Ejemplo sintético con dos fuentes. Los nombres de control representan versiones fijadas por el adaptador. Usar revisiones inmutables y huellas reales de variantes en el paquete de proyecto.

```json
{"version":1,"sources":{"app":"v1","docs":"v3"},"cases":["example"],
 "variants":[{"id":"A","sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
             {"id":"B","sha256":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}],
 "repetitions":2,"max_runs":4,"threshold_pct":10,
 "controls":{"provider":"fixture","model":"fixture","effort":"fixture","client":"fixture",
             "tools":"fixture","limits":"fixture","rubric":"fixture","environment":"fixture"}}
```

Para comparar, entregar una lista JSON con una fila por paso. Cada fila lleva `id` del paso, `plan_sha256`, `controls` observado, `evidence_sha256` del registro único de ejecución, `task_verdict` (pass, fail o null) e `input_tokens` (entero positivo o null). Ver [pruebas ejecutables](test_cli.py). El adaptador deberá comprobar los artefactos reales, procedencia, versiones, límites y revisión antes de emitir filas. El núcleo comprueba coherencia declarada, no autenticidad. Una falta de datos o un fallo impiden una señal favorable. No hay adopción automática. El límite de 40 intentos por plan se conserva del piloto.


Verificar con `python -I -S -B test_cli.py` y `python -I -S -B test_comparison.py`. La identidad del plan cubre su JSON normalizado. El consumidor debe fijar y verificar la versión del motor por separado. Para comparar, conservar todos los intentos y sus controles reales. No presentar datos sintéticos como mediciones.

## Trabajo en equipo

La [guía de colaboración](TEAM.md) distribuye responsabilidades, explica cómo actualizar el motor y propone qué conservar y cómo presentar una decisión. La [interfaz experimental de Windows](runtime/README.md) tiene una autorización separada.

## Ejemplo de uso

[Las evaluaciones de Guitracker](https://github.com/diazgonza17/guitracker/tree/main/evals) tienen seis casos en el [formato común](runtime/README.md#formato-de-un-caso), uno con prueba oculta. Los casos viven en el proyecto que los mantiene.

## Diagnóstico opcional

En la rama principal, [pruebas de procesos y permisos en Windows](runtime/README.md). Se ejecutan por separado y no son necesarias para comparar resultados.

## Mantenimiento

Revisar cambios al cálculo con casos positivos, negativos e incompletos. Validar entradas antes de agregar. Evitar dependencias de proyectos, cuotas, datos personales o respuestas de evaluaciones. Una versión nueva se adopta explícitamente en cada proyecto. La versión 0.1.1 no incluye ejecución de modelos ni aislamiento del proceso.

## Licencia

[MIT](LICENSE) · 2026 diazgonza17.
