"""Chat with your data, candidata B: un agente que encadena análisis (docs/agentes/chat-datos/diseno.md).

En cada paso el modelo devuelve un pedido en JSON, con el mismo catálogo y el mismo formato que el
flujo fijo (``chat_datos.CATALOGO``), o ``{"analisis": "responder"}`` cuando ya tiene lo que necesita.
El código valida y ejecuta cada pedido con los mismos controles (unidades, cambios inválidos) y le
devuelve el resultado. Son como mucho ``MAXIMO_PASOS`` pasos; después se explica con el mismo
validador de cifras que el flujo fijo, sobre todos los resultados.

No suma permisos: las acciones son las mismas operaciones de solo lectura, sobre una copia de las
reglas, y no hay operación de publicar ni de guardar.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from relevo.cartera import CarteraInvalida
from relevo.chat_datos import (
    CATALOGO,
    DatosDelChat,
    Plan,
    Respuesta,
    SinCambios,
    Turno,
    _explicar_validado,
    _historial,
    a_datos,
    control_de_unidades,
    ejecutar,
    leer_plan,
)
from relevo.clientes_claude import ClienteClaude
from relevo.reglas import ReglasInvalidas
from relevo.simulador import MAXIMO_PUNTOS, CambioInvalido

MAXIMO_PASOS = 6

SISTEMA_PASO = """\
Sos el agente de un chat sobre los datos de un motor de decisión de riesgo crediticio para PyMEs \
y monotributistas argentinos. Para responder al analista podés correr análisis, de a uno por paso, \
y ver el resultado de cada uno antes de pedir el siguiente. En cada paso devolvés un pedido en \
JSON y nada más (sin texto antes ni después, sin markdown)."""

PROMPT_PASO = (
    "Análisis disponibles (uno por paso):\n\n"
    + CATALOGO
    + """\
- "responder": ya tenés lo que hace falta para contestar, o la pregunta no necesita datos o no \
entra en ningún análisis. Otro paso escribe la respuesta con los resultados que corriste; no la \
escribas acá. {{"analisis": "responder"}}

Para proponer un cambio de política, simulá las candidatas: solo se puede proponer una que esté \
simulada. Las cuentas (diferencias, pendientes) ya vienen en cada resultado. Tenés como mucho \
{maximo_pasos} pasos; te quedan {quedan}.

Flujos: {flujos}

{reglas}

Conversación previa (con el pedido que resolvió cada respuesta):
{historial}

Pregunta del analista:
{pregunta}

Pasos que ya corriste:
{pasos}

Devolvé solo el JSON del próximo pedido."""
)


def responder(pregunta: str, historial: Sequence[Turno], datos: DatosDelChat, cliente: ClienteClaude) -> Respuesta:
    flujos = datos.flujos()
    reglas = "\n\n".join(datos.contexto_reglas(f) for f in flujos)
    pasos: list[dict[str, Any]] = []
    plan_final, resultado_final, error_final = Plan("ninguno"), None, None
    for paso in range(MAXIMO_PASOS):
        prompt = PROMPT_PASO.format(
            maximo=MAXIMO_PUNTOS,
            maximo_pasos=MAXIMO_PASOS,
            quedan=MAXIMO_PASOS - paso,
            flujos=", ".join(f"{id} ({nombre})" for id, nombre in flujos.items()),
            reglas=reglas,
            historial=_historial(historial, con_plan=True),
            pregunta=pregunta,
            pasos=_pasos(pasos),
        )
        texto = cliente.completar(prompt, [], SISTEMA_PASO)
        if _es_responder(texto):
            break
        plan = leer_plan(texto, flujos)
        if plan.analisis == "ninguno":
            pasos.append({"pedido": texto.strip()[:500], "error": plan.motivo})
            continue
        if unidades := control_de_unidades(plan, pregunta):
            pasos.append({"pedido": plan.a_dict(), "error": unidades})
            continue
        try:
            resultado = ejecutar(plan, datos)
        except (CambioInvalido, ReglasInvalidas, SinCambios) as e:
            pasos.append({"pedido": plan.a_dict(), "error": str(e)})
            error_final = str(e)
            continue
        except CarteraInvalida as e:
            pasos.append({"pedido": plan.a_dict(), "error": f"no se pudo leer la cartera: {e}"})
            error_final = f"no se pudo leer la cartera: {e}"
            continue
        pasos.append({"pedido": plan.a_dict(), "resultado": a_datos(resultado)})
        plan_final, resultado_final, error_final = plan, resultado, None

    contexto: dict[str, Any] | None = {"pasos": pasos} if pasos else None
    return _explicar_validado(pregunta, historial, plan_final, resultado_final, error_final, contexto, cliente)


def _es_responder(texto: str) -> bool:
    inicio, fin = texto.find("{"), texto.rfind("}")
    try:
        datos = json.loads(texto[inicio : fin + 1]) if inicio >= 0 else None
    except json.JSONDecodeError:
        return False
    return isinstance(datos, dict) and datos.get("analisis") in ("responder", "ninguno")


def _pasos(pasos: Sequence[dict[str, Any]]) -> str:
    if not pasos:
        return "(ninguno)"
    return "\n".join(f"{i}. {json.dumps(p, ensure_ascii=False, separators=(',', ':'))}" for i, p in enumerate(pasos, 1))
