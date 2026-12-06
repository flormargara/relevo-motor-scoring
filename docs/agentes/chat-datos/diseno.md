# Diseño — Chat with your data v2

Etapa 4 (`design`) del ADLC. **El toolkit no tiene esta etapa escrita:** lo que sigue es lo acordado con la responsable para este caso, no una práctica del toolkit.

- **Fecha y decisión:** 2026-12-06, Florencia Margara. Se construyen dos candidatas y se elige por la eval (etapa 5).
- **Punto de partida:** línea base de `a4cd372` (`evals/chat_datos/README.md`). Lo que hay que resolver:
  1. Cuentas propias en el texto (25 de 26 graves).
  2. El prompt de la curva pide pendientes que nadie calcula.
  3. Unidades: "12 %" que llega como 0,01.
  4. Proponer: hoy depende de que el modelo arme la curva correcta.

## Lo común a las dos candidatas

Va en código porque no depende de cuánto razone el modelo.

| Pieza | Qué hace | Resuelve |
|---|---|---|
| Cifras derivadas | El resultado trae ya calculadas las diferencias contra la vigente (aprobadas, tasa en puntos, monto, PD), las pendientes entre puntos de una curva y los totales por modelo | 1, 2 |
| Validador de cifras | Cada número del texto tiene que estar en el resultado, en la pregunta o en el pedido. Si no, se pide reescribir una vez con la lista de cifras sueltas; si vuelve a fallar, el texto se muestra con un aviso visible y sin botón de borrador | 1 |
| Control de unidades | Si la pregunta dice "N %" y un cambio pone un valor en (0, 1] que no es N/100, el pedido se rechaza como inválido y se vuelve a planificar con ese error | 3 |
| Qué se simuló | El texto empieza con la lista de cambios aplicados, escrita por código desde `cambios_respecto_de_la_vigente`, no por el modelo | 3 (lo vuelve visible) |
| Prompts | Los porcentajes de las reglas van como fracción; proponer está permitido siempre que la propuesta sea una candidata simulada; las cifras salen solo del resultado | 1, 3, 4 |

Puntos de control humano, sin cambios: guardar el borrador es un botón que la persona aprieta después de ver la lista de cambios, y publicar sigue en Backoffice con el diff.

## Candidata A: flujo fijo con propuesta en código

Mismo flujo de dos llamadas. Se suma un análisis `propuesta` al catálogo: el modelo traduce el requerimiento a un objetivo y una restricción, por ejemplo `{"parametro": "corte_rating", "objetivo": "aprobacion", "restriccion": {"metrica": "pd_corregida_promedio", "maximo": 0.03}}`. El código recorre todos los cortes en una sola curva, elige el mejor que cumple y lo devuelve junto con la curva. El modelo solo explica.

- Un rating que pasa a aprobarse necesita un spread. Se usa el más alto de los aprobados, como hoy la X usa el de la E (confirmado por la responsable, 2026-12-06). La propuesta lo dice, y el spread real se fija al publicar.
- Requerimientos fuera de ese molde (otro parámetro, dos restricciones) caen en `curva` o `ninguno`.

## Candidata B: agente con herramientas

El modelo encadena pasos: en cada uno devuelve una acción en JSON (`monitoreo`, `evaluaciones`, `simular`, `curva` o `responder`), el código la ejecuta con los mismos validadores y le devuelve el resultado. Tiene un máximo de 6 pasos. Va por el mismo `ClienteClaude` (CLI o API), sin herramientas del cliente: el texto JSON es la herramienta.

- Más flexible para requerimientos libres. Hace más llamadas por pregunta: es más caro y más lento.
- Las acciones son las mismas operaciones de solo lectura. No suma permisos.

## Cómo se elige (etapa 5)

1. Las dos se miden con los 35 casos, 3 repeticiones, y se comparan contra la línea base con `compare_evals.py`.
2. Primero lo grave, después el promedio. Si las dos cumplen, gana la más simple (A), salvo que B resuelva casos de proponer que A no.
3. Se informa costo y tiempo por pregunta (llamadas y segundos), que la responsable pidió relevar.

## Resultado (2026-12-06)

35 casos × 3 con `claude-haiku-5-5` por CLI, calificados con las revisiones a mano de `evals/chat_datos/revisiones/`.

| | Línea base (v1) | A: flujo | B: agente |
|---|---|---|---|
| Casos con error grave | 13 | 1 (`chat-31`: la reescritura se filtró al texto) | 6 |
| Correctas, sin "no responder" | 64,4 % | 92,2 % | 88,9 % |
| Proponer: corridas correctas | 2 de 9 | 8 de 9 (la novena también da el óptimo) | 7 de 9 |
| Llamadas por pregunta | 2,1 | 2,2 | 3,7 (hasta 7) |
| Segundos por pregunta (media / p90) | 19 / 32 | 21 / 36 | 33 / 61 |

- **B** declaró un ganador entre los modelos del split, invirtió la lectura de un killer, simuló cambios no pedidos (promover un modelo con cortes y spreads inventados, que el botón de borrador habría ofrecido guardar) y eligió spreads por su cuenta. En 1 de 3 corridas de `chat-31` encontró algo que A no puede: quitar la derivación `sin_antecedentes_bcra` y aprobar F (1.052 aprobadas, 2,65 %), sacando un control humano.
- **Elegida: A** (la responsable, 2026-12-06). El código de B se sacó; queda en la historia de git (`d7bfc49`) y sus resultados en la eval.
- Dos iteraciones de A hasta cumplir el criterio:
  1. El validador no aceptaba "baja 7,3 puntos" contra `-7.3`: los graves de la primera medición eran eso. La reescritura no se menciona en la respuesta. El planificador simula cuando preguntan por los que entran (`chat-13`, y `chat-30` de reserva que confirma el arreglo).
  2. Cada corte del monitoreo trae `senal_de_subestimacion`, calculada por código (`chat-10`: "es significativo solo por el lado del número de casos" con un IC que contiene el 1). No hay caso de reserva parecido que lo confirme.
- **A3 cumple:** 0 graves, 98,9 % correctas, 2,05 llamadas y 18 s por pregunta.
