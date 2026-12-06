# Ficha del agente — Chat with your data v1 (flujo actual)

Plantilla: `domains/agents/templates/ficha-agente.md` del toolkit. Revisada contra `a4cd372`. Hechos y contexto en `DISCOVERY.md`.

## Tarea
- **Qué resuelve y para quién:** ayudar a la dueña de la política de crédito a analizar la cartera y las reglas y a diseñar cambios de política. Responde con datos (evaluaciones, monitoreo), simula escenarios y **propone cambios** a partir de los resultados o de un requerimiento ("subir la aprobación sin pasar X % de mora"), explicando los motivos. Decidido el 2026-12-06.
- **Hoy hace:** responder y simular. **No propone:** su prompt le prohibe elegir el corte.
- **Responsable que acepta las versiones:** Florencia Margara.
- **Nivel:** flujo fijo de dos llamadas (planificar → código ejecuta → explicar). Para explicar y simular un cambio pedido alcanza. Para proponer quizás no: hay que probar candidatas y mirar resultados, y los pasos no se conocen de antemano. **Lo decide la eval** (casos de proponer medidos con el flujo actual), no esta ficha.

## Qué hace el sistema con la salida
| Salida | Se muestra / es un dato / ejecuta algo | Qué la valida | Quién nota un error |
|---|---|---|---|
| Pedido (plan) | Ejecuta un análisis de solo lectura | `leer_plan`, `aplicar_cambios`, validación de reglas. Nada controla que sea lo pedido | La responsable, si lee la lista de cambios de la tabla |
| Texto | Se muestra | Nada | La responsable, si lo compara con la tabla |
| Cambios del pedido | El botón "Guardar como borrador" los guarda tal cual | Validación de reglas | Quien publica, en "Cambios" del editor de reglas (`diff_reglas`) |

- **Nunca, por decisión de la responsable (2026-12-06):**
  1. Proponer un cambio sin su simulación calculada por el motor.
  2. Guardar o publicar: el borrador lo guarda una persona que vio la lista de cambios, y publicar sigue en Backoffice.
  3. Dar cifras sin respaldo: ningún número que no salga de un cálculo del código, aunque esté bien hecho.
- **Nunca, por los ADR 0001 y 0008:** decidir un veredicto, modificar evaluaciones, reglas o modelos, consultar fuentes (simula sobre datos ya consultados).
- **No se fijó como límite:** mostrar datos de solicitantes. Hoy ve solo agregados, así que no puede.
- **Si falla o no responde:** la app muestra el error (`AgenteNoDisponible`, HTTP 503). Nada depende del chat (ADR 0008).

## Versión
- Modelo: `claude-haiku-5-5` (`clientes_claude.MODELO`).
- Prompts: `SISTEMA_PLAN`, `PROMPT_PLAN`, `SISTEMA_EXPLICAR`, `PROMPT_EXPLICAR` en `src/relevo/chat_datos.py`, commit `a4cd372`.
- Cliente: `ClaudeCLI` por defecto (`RELEVO_AGENTE=cli`); `ClaudeAPI` se mide aparte.

## Entradas y permisos
| Entrada o herramienta | Para qué | Alcance | ¿La escribe un tercero? |
|---|---|---|---|
| Pregunta e historial (últimos 20 turnos, con los pedidos anteriores) | Interpretar y explicar | Lo que manda el navegador | La usuaria; el historial viaja desde el navegador sin firmar |
| Reglas vigentes de todos los flujos, con descripciones | Armar cambios | Solo las vigentes | **Sí:** quien edita reglas en Backoffice |
| Catálogo de variables | Armar condiciones | Del flujo | No (código) |
| Resultado del análisis | Explicar | Agregados, sin CUIT | No (código); la cartera viene de sistemas de la entidad |
| `motivo` del pedido | Llega al explicador | — | **El planificador:** texto del modelo que pasa de una llamada a la otra |
| Herramientas del cliente | Ninguna | `--tools ""`, `--safe-mode` | — |

- **Datos personales o sensibles:** ninguno en el prompt (solo agregados). Se envían a Anthropic por CLI o API.
- **Prueba del señuelo:** pendiente (va en la eval).

## Evals
- Criterio aprobado: pendiente (`criterio.md`).
- Última corrida: ninguna.
- Fallas conocidas sin resolver: ver `DISCOVERY.md`, "Otros hallazgos".

## Límites
- Qué no se midió: todo.
- Situaciones en las que no hay que usarlo: con datos reales de clientes, hasta que haya login, roles y aislamiento por cliente (ADR 0008).
