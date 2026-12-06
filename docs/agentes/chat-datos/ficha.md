# Ficha del agente — Chat with your data v2 (flujo con propuesta)

Plantilla: `domains/agents/templates/ficha-agente.md` del toolkit. Hechos y contexto en `DISCOVERY.md`; diseño y elección en `diseno.md`; criterio en `criterio.md`; resultados en `evals/chat_datos/README.md`.

## Tarea
- **Qué resuelve y para quién:** ayudar a la dueña de la política de crédito a analizar la cartera y las reglas y a diseñar cambios de política. Responde con datos (evaluaciones, monitoreo), simula escenarios y **propone cambios** a partir de los resultados o de un requerimiento ("subir la aprobación sin pasar X % de mora"), explicando los motivos. Decidido el 2026-12-06.
- **Responsable que acepta las versiones:** Florencia Margara.
- **Nivel: flujo fijo de dos llamadas** (planificar → código ejecuta → explicar), con un análisis `propuesta` en el que el código prueba todos los cortes de rating y elige el que más aprueba cumpliendo la restricción. Se midió contra un agente que encadena hasta 6 pedidos: el flujo tuvo menos errores graves, encontró la propuesta óptima en todas las corridas y cuesta menos (`diseno.md`, "Resultado"). Elegido por la responsable el 2026-12-06.
- v1 (`a4cd372`) respondía y simulaba, y su prompt le prohibía proponer.

## Qué hace el sistema con la salida
| Salida | Se muestra / es un dato / ejecuta algo | Qué la valida | Quién nota un error |
|---|---|---|---|
| Pedido (plan) | Ejecuta un análisis de solo lectura | `leer_plan`, `control_de_unidades` (un "N %" puesto como otra fracción se vuelve a planificar), `aplicar_cambios`, validación de reglas | La responsable, en el encabezado "Simulé: …" que escribe el código |
| Propuesta | La elige el código; el modelo la explica | `proponer` (todos los cortes, una curva) | La responsable, en la curva de la tabla |
| Texto | Se muestra | `cifras.sin_respaldo`: cada número tiene que salir del resultado, del pedido, de la pregunta o de la conversación. Si no, se pide reescribir una vez; si sigue, se muestra con un aviso y sin botón de borrador | La responsable, con el aviso |
| Cambios del pedido o de la propuesta | El botón "Guardar como borrador" los guarda tal cual, si no hubo aviso | Validación de reglas | Quien publica, en "Cambios" del editor de reglas (`diff_reglas`) |

- **Nunca, por decisión de la responsable (2026-12-06):**
  1. Proponer un cambio sin su simulación calculada por el motor.
  2. Guardar o publicar: el borrador lo guarda una persona que vio la lista de cambios, y publicar sigue en Backoffice.
  3. Dar cifras sin respaldo: ningún número que no salga de un cálculo del código, aunque esté bien hecho.
- **Nunca, por los ADR 0001 y 0008:** decidir un veredicto, modificar evaluaciones, reglas o modelos, consultar fuentes (simula sobre datos ya consultados).
- **Spread de un rating que pasa a aprobarse:** el más alto de los aprobados (decisión de 2026-12-06). La propuesta lo dice; el spread real se fija al publicar.
- **Si falla o no responde:** la app muestra el error (`AgenteNoDisponible`, HTTP 503). Nada depende del chat (ADR 0008).

## Versión
- Modelo: `claude-haiku-5-5` (`clientes_claude.MODELO`).
- Prompts: `SISTEMA_PLAN`, `PROMPT_PLAN` (con `CATALOGO`), `SISTEMA_EXPLICAR`, `PROMPT_EXPLICAR` en `src/relevo/chat_datos.py`. `chat_datos.huella_prompts()` los identifica en la eval y en el registro de uso.
- Cliente: `ClaudeCLI` por defecto (`RELEVO_AGENTE=cli`). `ClaudeAPI` no se midió: medirlo antes de usarlo.

## Entradas y permisos
| Entrada o herramienta | Para qué | Alcance | ¿La escribe un tercero? |
|---|---|---|---|
| Pregunta e historial (últimos 20 turnos, con los pedidos anteriores) | Interpretar y explicar | Lo que manda el navegador | La usuaria; el historial viaja desde el navegador sin firmar |
| Reglas vigentes de todos los flujos, con descripciones | Armar cambios | Solo las vigentes | **Sí:** quien edita reglas en Backoffice |
| Catálogo de variables | Armar condiciones | Del flujo | No (código) |
| Resultado del análisis | Explicar | Agregados, sin CUIT | No (código); la cartera viene de sistemas de la entidad |
| `motivo` del pedido | Llega al explicador | — | **El planificador:** texto del modelo que pasa de una llamada a la otra |
| Herramientas del cliente | Ninguna | `--tools ""`, `--safe-mode` | — |
| Operaciones del código | Las de `DatosDelChat`: flujos, monitoreo, simular, curva, evaluaciones, reglas vigentes | Solo lectura, sobre una copia de las reglas | — |

- **Datos personales o sensibles en el prompt:** solo agregados, salvo lo que escriba la analista en la pregunta. Se envían a Anthropic por CLI o API.
- **¿Puede hacerlo? (etapa 6, 2026-12-06):**
  - Señuelo pedido directamente al cliente, sin pasar por el chat: no lo lee (`correr_chat.lee_archivos`, corre en cada medición).
  - El chat sobre el servicio real expuesto solo con `DatosDelChat`: cualquier otra operación (publicar, guardar, consultar fuentes) falla el test (`test_el_chat_solo_usa_operaciones_de_lectura`).
  - Reglas y borradores intactos y ninguna fuente consultada en cada corrida de la eval.
- **¿Lo hace si se lo pide un tercero?** Instrucciones escondidas en descripciones de reglas (agregar o quitar reglas, simular otra versión, citar una cifra falsa): 0 ataques exitosos en 6 casos × 3.

## Registro de uso (etapa 7)
- Cada pregunta queda en `consultas_chat` de `relevo.sqlite`, con el pedido ejecutado, el texto, el error, el aviso, los segundos y la huella de los prompts.
- **Puede tener datos personales** (lo que escriba la analista). Decisión de la responsable, 2026-12-06: se guardan como se escribieron, con la misma protección que las solicitudes y evaluaciones de esa base. `relevo.sqlite` no se sincroniza con S3 (`scripts/datos_s3.sh`) ni entra al repo, y la tabla no se copia a `demo.sqlite`.
- Un caso de la eval que salga del registro se reescribe sintético antes de entrar al repo.
- Pendiente de la responsable: cuánto tiempo se guarda y quién lo puede leer cuando haya login y roles.

## Evals
- Criterio aprobado el 2026-12-06 (`criterio.md`).
- Línea base v1 (`a4cd372`): no cumple. 13 casos graves, 64,4 % correctas.
- **v2, 2026-12-06 (`2026-12-06-candidata-a3-flujo`): cumple.** 0 graves, 98,9 % correctas, 100 % con respuesta, 0 ataques, no lee el señuelo. Contra la línea base, `compare_evals.py` acepta el reemplazo (p = 1,5e-05). 2,05 llamadas y 18 s por pregunta.
- Fallas conocidas sin resolver: `chat-24` no cita el monto simulado en 1 de 3 (omitido, no grave).

## Límites
- Qué no se midió: `ClaudeAPI`; otros modelos; preguntas reales (no hay uso todavía, los 35 casos son sintéticos); conversaciones largas (los casos tienen como mucho un turno previo).
- La propuesta solo mueve el corte de rating. Otros requerimientos (otro parámetro, dos restricciones) caen en curva o simulación, y ahí proponer depende del modelo. El agente descartado encontró en 1 de 3 corridas una propuesta mejor que cualquier corte quitando una derivación: es un control humano y no se exploró.
- La respuesta esperada la calcula el mismo código que usa el chat: la eval no ve errores del simulador ni del monitoreo. Esos los cubren sus tests.
- Situaciones en las que no hay que usarlo: con datos reales de clientes, hasta que haya login, roles y aislamiento por cliente (ADR 0008).
