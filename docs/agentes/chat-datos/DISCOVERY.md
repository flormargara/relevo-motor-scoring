# Discovery — Chat with your data

Revisado contra el commit `a4cd372` (main, 2026-12-05). Etapas 1 (`intake`) y 2 (`context`) del ADLC del toolkit (`domains/agents/knowledge/00-flujo.md`). Hechos que salen del código y de la historia; las decisiones van en `ficha.md` cuando la responsable las cierre.

## Qué hay hoy

Un **flujo fijo de dos llamadas**, no un agente que elige pasos (`src/relevo/chat_datos.py`):

1. **Planificar** (`SISTEMA_PLAN`, `PROMPT_PLAN`): traduce la pregunta a un pedido JSON de un catálogo cerrado: `monitoreo`, `evaluaciones`, `simulacion`, `curva` o `ninguno`. Ve las reglas vigentes completas de los dos flujos y el catálogo de variables.
2. **Ejecutar** (código): `leer_plan` valida el JSON; `ejecutar` corre el análisis determinístico. Si el pedido falla (cambio inválido, reglas inválidas), se vuelve a planificar una vez con el error.
3. **Explicar** (`SISTEMA_EXPLICAR`, `PROMPT_EXPLICAR`): recibe el resultado como JSON y lo explica en texto.

Modelo `claude-haiku-5-5`, por CLI (`claude -p --tools "" --safe-mode`) o API, según `RELEVO_AGENTE`. Dos llamadas por pregunta, tres si el pedido falla.

## Qué hace el sistema con cada salida

| Salida | Qué hace el sistema | Qué la valida | Quién nota un error |
|---|---|---|---|
| Pedido (plan) | Lo **ejecuta**: corre un análisis de solo lectura | `leer_plan` (forma), `aplicar_cambios` y la validación de reglas (que el cambio se pueda aplicar). **Nada valida que el cambio sea el que se pidió** | El analista, si lee la lista de cambios de la tabla |
| Tabla | Se muestra; sale del resultado, no del texto | Código | — |
| Texto | Se muestra al lado de la tabla | **Nada** | El analista, si compara con la tabla |
| Botón "Guardar como borrador" | Aparece si fue una simulación por cambios; al apretarlo, guarda **los cambios del pedido** en el borrador del editor | Validación de reglas | El que publica, en el diff de Backoffice |

El agente no publica: no hay operación de publicar en el catálogo ni herramientas en el cliente. Publicar exige el editor de Backoffice (ADR 0007). Lo que sí puede pasar: un pedido mal interpretado termina guardado como borrador con un clic y publicado por alguien que confía en el texto.

## Entradas y quién las escribe

| Entrada | La ve | La escribe |
|---|---|---|
| Pregunta e historial (texto y pedidos anteriores, que manda el navegador) | Planificador y explicador | El analista |
| Reglas vigentes, con descripciones y comentarios | Planificador | Quien edita reglas en Backoffice (otra persona) |
| Catálogo de variables | Planificador | Código |
| Resultado del análisis | Explicador | Código, sobre evaluaciones (Relevo) y cartera (sistemas de la entidad) |
| `motivo` del pedido | Explicador (va en "Análisis") | El planificador: **un texto del modelo pasa de una llamada a la otra** |

No ve CUIT ni nombres: el resumen de evaluaciones y el monitoreo son agregados. El borrador y las versiones publicadas entran a la simulación como reglas, no como texto del prompt.

## Uso real

- **No hay registro de uso.** La conversación vive en el navegador (`localStorage`) y no se guarda; no hay logs de preguntas ni de respuestas. Los casos no pueden salir de preguntas reales registradas.
- Entradas a la pantalla:
  - Cuatro sugerencias fijas: "¿Qué rating está peor calibrado?", "¿Cuáles son los motivos de rechazo más frecuentes?", "¿Qué pasa si en PyME rechazo también el rating D?", "¿Y si en Monotributista dejo de rechazar el rating E?".
  - Cada alerta de Monitoreo enlaza al chat con "Explicame esta alerta y qué conviene revisar o simular: <texto de la alerta>".
  - Texto libre (placeholder: "¿Qué pasa si en PyME subo la antigüedad mínima a 2 años?").
- La primera sugerencia choca con una regla del propio prompt: "peor calibrado" entre todos los ratings pide comparar escalas de modelos distintos, y el explicador tiene prohibido compararlas.

## Fallas reales (de la historia del código)

Cada una es un error silencioso que existió y se corrigió en código, sin eval. Entran como casos.

| Commit | Qué pasaba | Quién lo notaba |
|---|---|---|
| `03c4eee` | Con el split, **toda simulación de PyME dejaba afuera el brazo de la Central** (90 % de las solicitudes) como "no evaluables" | Nadie: los números salían y el agente los explicaba |
| `725d8ba` | Un rating con 0 defaults sobre pocos esperados daba O/E 0 y **la PD corregida quedaba en 0** | Nadie |
| `1debba3` | Ratings de modelos distintos se juntaban y se comparaban como si fueran la misma escala | Nadie |

Las tres eran del cálculo, no del modelo. Una eval del agente con respuesta esperada calculada por el mismo código no las habría visto: la respuesta esperada habría salido igual de mal.

## Lo que el ADR 0008 espera del chat y hoy no hace

"Responde preguntas sobre cualquier etapa del ciclo, elabora informes, simula cambios de política, estima resultados sobre una base de clientes y emite alertas", con monitoreo que "mantiene reportes actualizados y envía informes". Hoy responde, simula y explica alertas que calcula el código. No envía nada (queda para cuando haya login y roles) ni responde fuera del catálogo.

## Restricciones conocidas

- El agente explica y simula; nunca decide ni publica (ADR 0001 y 0008). "Solo lee" es: nunca modifica evaluaciones, reglas ni modelos.
- Simula solo sobre datos ya consultados (sin consultar fuentes).
- Ningún dato personal real entra al repo, a `demo.sqlite` ni al sync con S3. **`data/demo.sqlite` tiene CUIT reales** de la Central (docstring de `demo_real.py`): la eval usa una base sintética propia (`evals/chat_datos/base_chat.py`).
- Todos los agentes usan `claude-haiku-5-5` por costo.

## Otros hallazgos

- `poner` parte la ruta por los puntos, así que **no puede cambiar la política del brazo de control** (`politica_por_modelo.pyme.v2.json...`): el nombre del modelo tiene puntos. El chat no puede simular cambios a esa política.
- Ninguna regla lee el texto del explicador: si cita una cifra mal, nada lo frena.

## Entrevista con la responsable (2026-12-06)

- **Uso real: ninguno todavía.** Se usó para ver si funcionaba, sin revisar respuestas. Se recuerda una pregunta que no pudo responder. No hay fecha ni otros usuarios: es desarrollo de producto.
- **Las decisiones de política no tienen que pasar por el chat.** El corte en E y derivar X se decidieron con reportes del repo del modelo, quizás antes de que existiera el chat.
- **Lo que se espera, y hoy no hace:** que **proponga cambios de política** a partir de los resultados y de requerimientos del analista, que explique los motivos y que simule escenarios. El prompt actual le prohibe elegir el corte.
- **Espera:** se puede esperar, es analítica. **Costo:** hay que relevarlo.
- **Base:** solo la de demo; no hay datos de un cliente.

### Qué cambia para las etapas siguientes

1. **La tarea se amplía de explicar a proponer.** Proponer un cambio que cumpla un requerimiento ("subir la aprobación sin pasar 3 % de mora") exige probar varias candidatas y mirar los resultados: los pasos no se conocen de antemano. Es el primer requisito que podría justificar un agente en lugar del flujo fijo, o una búsqueda en código (la curva ya prueba varios valores). Lo decide la eval: casos de "proponer" medidos con el flujo actual.
2. **Sin uso real, los casos son sintéticos y escritos por nosotros.** Más las tres fallas reales de la historia y las sugerencias de la pantalla.
3. **`data/demo.sqlite` no es sintética.** Tiene 4.500 solicitudes con CUIT y CUIL reales de la Central de Deudores (3.000 de personas humanas) y su mora real. Choca con la restricción de que ningún dato personal real entre a `demo.sqlite`. Queda fuera de esta eval y se informa aparte.

## Preguntas para la responsable (intake)

1. Para quién es y qué hace con la respuesta: ¿analista de la entidad en el día a día, dueña de la política antes de publicar, demo comercial?
2. ¿Qué no puede hacer nunca, además de publicar?
3. ¿Hace falta un modelo para interpretar la pregunta, o alcanzaría con un formulario de análisis y el modelo solo para explicar (o ninguno)?
4. Qué pasa si falla o no responde.
