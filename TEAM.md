# Evaluaciones en equipo

El proyecto consumidor mantiene las tareas, el resultado que considera correcto y la entrada para colaboradores. Reflex aporta herramientas. Cada persona usa su propia cuenta y el presupuesto acordado. La demostración reproducible está en [Guitracker](https://github.com/diazgonza17/guitracker/tree/main/evals).

## Quién decide

| Decisión | Responsable | Comprobación antes de adoptar |
|---|---|---|
| Modificar código o una guía | Autor del cambio, humano o agente | Explicar la hipótesis y entregar un cambio revisable. |
| Cambiar criterios, referencias o casos | Responsable del dominio en el proyecto | Revisar el cambio por separado y probar ejemplos buenos, malos y sin cambio. |
| Cambiar el motor o sus límites | Mantenedor de Reflex | Probar el motor y publicar una revisión identificable. Cada proyecto decide cuándo adoptarla. |
| Gastar cuota o ampliar permisos | Titular de la cuenta y responsable del alcance | Aprobar casos, modelo, límites y plan exacto antes de lanzar. |
| Aceptar, conservar o rechazar | Persona responsable del proyecto | Revisar evidencia, efectos, criterios críticos y coste. Documentar discrepancias. |

Son acuerdos de revisión. GitHub no los impone por sí solo. En equipos de dos, pedir al otro integrante que revise cambios al evaluador o al criterio. Si una sola persona cumple ambos roles, separar las revisiones y explicitar la falta de independencia. Un cambio de criterio requiere una nueva referencia para comparar. No recalificar una campaña anterior con criterios ajustados a su resultado.

## Flujo de trabajo

1. Desde una versión confiable, fijar cada fuente por revisión, el motor y el contrato de evaluación. El evaluado recibe únicamente la consigna y la copia permitida. Separar código del evaluador, respuestas y archivos de cuenta. Un caso expuesto al editor pasa a desarrollo o regresión.
2. Comparar una sola variable. Para mejoras de documentación, mantener modelo, herramientas, entorno, versiones y criterios. Registrar todos los intentos y separar las interrupciones técnicas. Un cambio de proveedor comienza otra comparación.
3. Revisar la captura en el equipo de origen con el recibo guardado aparte. Contrastar cambios, uso de herramientas y afirmaciones con evidencia. Detener la promoción si falla el alcance, falta evidencia o hay desacuerdo sin resolver. Una verificación de integridad no califica el producto.
4. Proponer una decisión en el canal del cambio. Incluir éxitos sobre intentos, consistencia, tokens de entrada con caché incluida, salida, tiempo y límites del ensayo. Conservar lo actual si no hay ventaja demostrada. Registrar solo decisiones duraderas junto al conocimiento que afectan.
5. Para transferir una tarea, indicar proyecto y revisiones, objetivo, cambio, evidencia disponible, decisión pendiente y presupuesto restante. Un traspaso no hereda permisos ni sesiones. Usar rutas relativas.

## Actualizar el motor

El consumidor fija una revisión de Git y verifica los módulos por contenido. Probar una actualización en otro checkout. Revisar el diff del motor, regenerar únicamente las huellas de archivos revisados, ejecutar pruebas con datos ficticios y comparar controles de referencia. Probar también el rechazo de una versión alterada. Presentar el cambio de versión por separado. No actualizar una huella solo para hacer pasar una prueba. Volver a la revisión previa si falla la compatibilidad. Guardar la versión anterior para verificar ejecuciones pendientes.

## Evidencia y privacidad

- Compartir el resumen mínimo en el canal autorizado para el proyecto. Revisar incluso los datos agregados antes de publicarlos. No incluir cuentas, cuotas personales, rutas absolutas, prompts privados, capturas ni recibos. El revisor puede pedir una comprobación local o una reproducción independiente con presupuesto propio.
- Conservar localmente capturas y recibos separados durante la revisión y 30 días después del cierre. Luego revisar manualmente qué puede retirarse. Conservar evidencia en disputa, incidentes, calibraciones y experimentos de referencia hasta resolución explícita. Respetar cualquier plazo más restrictivo del proyecto.
- El plazo es una propuesta operativa para proyectos que adopten esta guía. No hay borrado automático. Quitar capturas impide verificaciones posteriores. Mantener el registro de intento ocupado y el directorio de la posición. Nunca borrar una ejecución para reutilizarla.
- Mantener las claves y los materiales reservados fuera del checkout, incluso si es privado. El custodio entrega al editor solo resultados filtrados. Cada proyecto decide si necesita un almacén restringido adicional.

## Entrega breve para una revisión

Copiar en el PR o conversación del equipo cuando haya una decisión que tomar. Omitir campos sensibles. No agregar un informe al repositorio por cada ejecución.

```text
Objetivo y cambio propuesto
Fuentes, versiones, plan y condiciones fijas
Casos y aciertos sobre intentos, fallos y controles
Consumo y tiempo por variante, alcance de la comparación
Verificación realizada, responsable y límites de la evidencia
Recomendación, desacuerdos y decisión pendiente
```
