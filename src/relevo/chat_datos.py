"""Chat with your data: preguntas sobre evaluaciones, cartera y políticas (ADR 0008).

Cada pregunta pasa por tres pasos, y el agente nunca hace cuentas (ADR 0001):

1. **Interpretar**: el agente traduce la pregunta a un pedido de un catálogo cerrado de
   análisis (``Plan``), en JSON. Si no entra en el catálogo, lo dice.
2. **Ejecutar**: el código valida el pedido y corre el análisis, que es determinístico
   (``monitoreo``, ``simulador``, resumen de evaluaciones).
3. **Explicar**: el agente recibe el resultado y lo explica. La pantalla dibuja las tablas
   desde el resultado, no desde el texto del agente.

Para simular, el agente puede proponer cambios a una copia de las reglas vigentes (con las
operaciones de ``simulador.aplicar_cambios``). Nunca las publica: lo más que puede pasar es
que el analista guarde esos cambios como borrador y los publique después desde Backoffice.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from relevo import cifras
from relevo.cartera import CarteraInvalida
from relevo.clientes_claude import ClienteClaude
from relevo.dominio import Veredicto
from relevo.monitoreo import Grupo, Informe, ResumenModelo, clave_rating, conteo_por_rating
from relevo.reglas import ReglasInvalidas
from relevo.repositorio import EvaluacionGuardada
from relevo.simulador import MAXIMO_PUNTOS, CambioInvalido, Curva, Simulacion

ANALISIS = ("monitoreo", "simulacion", "curva", "propuesta", "evaluaciones", "ninguno")
METRICAS = ("pd_corregida_promedio", "pd_promedio", "tasa_aprobacion")  # lo que una propuesta puede acotar
ORIGENES = ("cambios", "borrador", "version")


class DatosDelChat(Protocol):
    """Lo que el chat puede leer y calcular. Lo implementa la capa que compone la app."""

    def flujos(self) -> Mapping[str, str]: ...  # id -> nombre

    def monitoreo(self) -> Informe: ...

    def simular(self, flujo: str, origen: str, operaciones: Sequence[Mapping], version: int | None) -> Simulacion: ...

    def curva(self, flujo: str, comunes: Sequence[Mapping], puntos: Sequence[Mapping]) -> Curva: ...

    def evaluaciones(self) -> list[EvaluacionGuardada]: ...

    def contexto_reglas(self, flujo: str) -> str: ...  # reglas vigentes y catálogo de variables

    def contenido_reglas(self, flujo: str) -> Mapping[str, Any]: ...  # las vigentes como datos


@dataclass(frozen=True)
class Plan:
    analisis: str  # monitoreo | simulacion | curva | evaluaciones | ninguno
    flujo: str | None = None
    origen: str | None = None  # simulación: de dónde salen las reglas candidatas (cambios, borrador, version)
    version: int | None = None
    cambios: tuple[dict[str, Any], ...] = ()  # en la curva, los comunes a todos los puntos
    puntos: tuple[dict[str, Any], ...] = ()  # curva: {"etiqueta": ..., "cambios": [...]}
    motivo: str | None = None  # por qué no hay análisis
    restriccion: dict[str, Any] | None = None  # propuesta: {"metrica": ..., "maximo" | "minimo": ...}

    def a_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v not in (None, (), [])}


@dataclass(frozen=True)
class Turno:
    rol: str  # analista | agente
    texto: str
    plan: dict[str, Any] | None = None  # el pedido que resolvió esa respuesta


@dataclass(frozen=True)
class Respuesta:
    texto: str
    plan: Plan
    resultado: Informe | Simulacion | Curva | dict[str, Any] | None = None
    error: str | None = None
    datos: dict[str, Any] = field(default_factory=dict)  # lo que vio el agente
    aviso: str | None = None  # el texto tiene cifras que no salen del resultado

    def para_la_tabla(self) -> tuple[str, Any]:
        """Qué análisis y qué resultado dibuja la pantalla: una propuesta se dibuja como su curva."""
        if isinstance(self.resultado, Propuesta):
            return "curva", self.resultado.curva
        return self.plan.analisis, self.resultado

    def cambios_para_el_borrador(self) -> list[dict[str, Any]] | None:
        """Los cambios que el botón "Guardar como borrador" llevaría al editor, si corresponde."""
        if self.plan.analisis == "simulacion" and self.plan.origen == "cambios" and self.resultado is not None:
            return list(self.plan.cambios)
        if isinstance(self.resultado, Propuesta) and self.resultado.elegido is not None:
            return self.resultado.cambios[self.resultado.elegido] or None
        return None


# --- 1. interpretar ----------------------------------------------------------

SISTEMA_PLAN = """\
Sos el planificador de un chat sobre los datos de un motor de decisión de riesgo crediticio \
para PyMEs y monotributistas argentinos. No respondés la pregunta: la traducís a un pedido de \
análisis, en JSON, y nada más que el JSON (sin texto antes ni después, sin markdown)."""

# Los análisis del catálogo, con el formato de su JSON.
CATALOGO = """\
- "monitoreo": cómo se comporta la cartera otorgada contra la PD del scorecard: default \
esperado contra observado (O/E) por rating, cohorte de desembolso, segmento, versión de \
reglas y modelo que decidió (con un split, compara los modelos: aprobación, calibración de la PD y \
default en una ventana común); mora temprana; alertas; embudo otorgadas → convertidas → desembolsadas. \
Los ratings van por modelo: cada modelo tiene su escala.
  {{"analisis": "monitoreo"}}

- "evaluaciones": qué decidió el motor: solicitudes por veredicto, segmento y rating, motivos \
de rechazo y derivación más frecuentes, montos pedidos y ofrecidos.
  {{"analisis": "evaluaciones"}}

- "simulacion": qué habría pasado con otras reglas en un flujo. Vuelve a correr el motor sobre \
las evaluaciones guardadas (sin consultar fuentes) y compara con las reglas vigentes. Las \
reglas candidatas salen de:
  - cambios a una copia de las vigentes: {{"analisis": "simulacion", "flujo": "pyme", \
"origen": "cambios", "cambios": [...]}}
  - el borrador del editor de reglas: {{"analisis": "simulacion", "flujo": "pyme", "origen": "borrador"}}
  - una versión publicada: {{"analisis": "simulacion", "flujo": "pyme", "origen": "version", "version": 2}}

  Operaciones para "cambios" (sobre las reglas vigentes que están abajo):
  - {{"op": "poner", "ruta": "politica.rechazar_ratings", "valor": ["D", "E"]}} (cualquier \
clave de politica o scorecard, con la ruta separada por puntos)
  - {{"op": "cambiar_regla", "seccion": "killers", "id": "<id>", "campos": {{"condicion": "..."}}}}
  - {{"op": "agregar_regla", "seccion": "killers" | "derivaciones", "regla": {{"id": "...", \
"descripcion": "...", "condicion": "...", "si_no_disponible": "continuar"}}, "despues_de": "<id opcional>"}}
  - {{"op": "quitar_regla", "seccion": "killers" | "derivaciones", "id": "<id>"}}
  - {{"op": "promover_modelo", "modelo": "<archivo del modelo, p. ej. cendeu-pyme.1.0.0.json>"}}: \
campeón contra retador. Ese modelo (del split o de la sombra) decide todas las solicitudes y los \
demás quedan en sombra; si tenía política propia (politica_por_modelo), pasa a ser la política.
  Las condiciones usan solo las variables del catálogo del flujo, con comparaciones, and/or/not, \
+ - * / y listas de constantes. Si el analista pide algo sobre lo que ya simuló ("y si además…"), \
partí de los cambios del pedido anterior y sumá los nuevos.
  Una pregunta sobre qué pasaría con un cambio de reglas (cuántos entran o salen, qué default real o \
qué PD tienen) es una simulación de ese cambio, aunque pregunte por default real: el resultado dice \
de quiénes hay default observado.
  Los porcentajes de las reglas van como fracción: "12 %" es 0.12, "35 %" es 0.35. Un rating que pasa \
a aprobarse necesita su spread en politica.spread_por_rating.

- "curva": aprobación contra riesgo para varios valores de un parámetro (un corte de rating, un \
monto, un umbral de una regla), para elegir dónde cortar. Cada punto es una candidata, con los \
mismos tipos de operaciones; "cambios" (opcional) se aplica a todos los puntos. Entre 2 y {maximo} \
puntos, ordenados de la política más permisiva a la más estricta; incluí la vigente como un punto \
sin cambios. Usala cuando el analista pide varios valores o "dónde conviene cortar"; para un solo \
cambio, "simulacion".
  {{"analisis": "curva", "flujo": "pyme", "cambios": [], "puntos": [{{"etiqueta": "rechaza desde F", \
"cambios": [{{"op": "poner", "ruta": "politica.rechazar_ratings", "valor": ["F", "G", "H", "I"]}}]}}, \
{{"etiqueta": "vigente", "cambios": []}}, ...]}}

"""

PROMPT_PLAN = (
    "Análisis disponibles (elegí uno):\n\n"
    + CATALOGO
    + """\
- "propuesta": el analista pide que le propongas un corte de rating que cumpla un requerimiento \
("aprobar lo más posible sin que la PD corregida pase 3 %", "que la PD baje de 2,4 % perdiendo la menor \
aprobación"). El código prueba todos los cortes y elige el que más aprueba cumpliendo la restricción. \
Métricas: "pd_corregida_promedio", "pd_promedio" (fracciones: 3 % es 0.03) o "tasa_aprobacion"; con \
"maximo" o "minimo".
  {{"analisis": "propuesta", "flujo": "pyme", "restriccion": {{"metrica": "pd_corregida_promedio", "maximo": 0.03}}}}

- "ninguno": la pregunta no necesita datos (un saludo, una aclaración sobre la respuesta \
anterior) o no entra en ningún análisis. {{"analisis": "ninguno", "motivo": "..."}}

Flujos: {flujos}

{reglas}

Conversación previa (con el pedido que resolvió cada respuesta):
{historial}

Pregunta del analista:
{pregunta}
{error}
Devolvé solo el JSON del pedido."""
)


def planificar(
    pregunta: str,
    historial: Sequence[Turno],
    datos: DatosDelChat,
    cliente: ClienteClaude,
    error: str | None = None,
) -> Plan:
    flujos = datos.flujos()
    prompt = PROMPT_PLAN.format(
        flujos=", ".join(f"{id} ({nombre})" for id, nombre in flujos.items()),
        reglas="\n\n".join(datos.contexto_reglas(f) for f in flujos),
        maximo=MAXIMO_PUNTOS,
        historial=_historial(historial, con_plan=True),
        pregunta=pregunta,
        error=f"\nEl pedido anterior falló: {error}. Corregilo.\n" if error else "",
    )
    return leer_plan(cliente.completar(prompt, [], SISTEMA_PLAN), flujos)


def leer_plan(texto: str, flujos: Mapping[str, str]) -> Plan:
    """El JSON del agente como ``Plan``, validado. Si no se puede leer, es un plan "ninguno"."""
    inicio, fin = texto.find("{"), texto.rfind("}")
    try:
        datos = json.loads(texto[inicio : fin + 1]) if inicio >= 0 else None
    except json.JSONDecodeError:
        datos = None
    if not isinstance(datos, dict) or datos.get("analisis") not in ANALISIS:
        return Plan("ninguno", motivo="no pude interpretar la pregunta como un análisis")
    analisis = datos["analisis"]
    if analisis == "propuesta":
        return _leer_propuesta(datos, flujos)
    if analisis not in ("simulacion", "curva"):
        return Plan(analisis, motivo=str(datos["motivo"]) if datos.get("motivo") else None)
    flujo, origen = datos.get("flujo"), datos.get("origen") or "cambios"
    if flujo not in flujos:
        return Plan("ninguno", motivo=f"no hay un flujo {flujo!r}")
    if origen not in ORIGENES:
        return Plan("ninguno", motivo=f"las reglas candidatas no pueden salir de {origen!r}")
    cambios = datos.get("cambios") or []
    if not _operaciones(cambios):
        return Plan("ninguno", motivo="los cambios tienen que ser una lista de operaciones")
    if analisis == "curva":
        puntos = datos.get("puntos")
        if not isinstance(puntos, list) or not all(
            isinstance(p, dict) and _operaciones(p.get("cambios") or []) for p in puntos
        ):
            return Plan("ninguno", motivo="los puntos de la curva tienen que tener una lista de cambios")
        if not 2 <= len(puntos) <= MAXIMO_PUNTOS:
            return Plan("ninguno", motivo=f"la curva lleva entre 2 y {MAXIMO_PUNTOS} puntos, no {len(puntos)}")
        return Plan("curva", flujo=flujo, cambios=tuple(cambios), puntos=tuple(puntos))
    version = datos.get("version")
    return Plan(
        "simulacion",
        flujo=flujo,
        origen=origen,
        version=int(version) if isinstance(version, int | str) and str(version).isdigit() else None,
        cambios=tuple(cambios),
    )


def _leer_propuesta(datos: Mapping[str, Any], flujos: Mapping[str, str]) -> Plan:
    flujo, restriccion = datos.get("flujo"), datos.get("restriccion")
    if flujo not in flujos:
        return Plan("ninguno", motivo=f"no hay un flujo {flujo!r}")
    if not isinstance(restriccion, dict) or restriccion.get("metrica") not in METRICAS:
        return Plan("ninguno", motivo=f"la restricción de la propuesta tiene que acotar una de: {', '.join(METRICAS)}")
    limites = {k: restriccion[k] for k in ("maximo", "minimo") if isinstance(restriccion.get(k), int | float)}
    if len(limites) != 1:
        return Plan("ninguno", motivo="la restricción lleva un máximo o un mínimo, numérico")
    return Plan("propuesta", flujo=flujo, restriccion={"metrica": restriccion["metrica"], **limites})


def _operaciones(cambios: Any) -> bool:
    return isinstance(cambios, list) and all(isinstance(c, dict) for c in cambios)


# --- 2. ejecutar ---------------------------------------------------------------


class SinCambios(ValueError):
    pass


def ejecutar(plan: Plan, datos: DatosDelChat) -> Informe | Simulacion | Curva | dict[str, Any] | None:
    """Corre el análisis. Lanza ``CambioInvalido``, ``ReglasInvalidas`` o ``CarteraInvalida``."""
    match plan.analisis:
        case "monitoreo":
            return datos.monitoreo()
        case "evaluaciones":
            return resumen_evaluaciones(datos.evaluaciones())
        case "simulacion":
            assert plan.flujo is not None
            if plan.origen == "cambios" and not plan.cambios:
                raise SinCambios("no hay cambios para simular")
            return datos.simular(plan.flujo, plan.origen, plan.cambios, plan.version)
        case "curva":
            assert plan.flujo is not None
            return datos.curva(plan.flujo, plan.cambios, plan.puntos)
        case "propuesta":
            assert plan.flujo is not None and plan.restriccion is not None
            return proponer(plan.flujo, plan.restriccion, datos)
    return None


@dataclass(frozen=True)
class Propuesta:
    """El corte de rating que más aprueba cumpliendo la restricción, elegido por código sobre una curva
    con todos los cortes. ``elegido`` es el índice del punto en la curva, o None si ninguno cumple."""

    flujo: str
    restriccion: dict[str, Any]
    curva: Curva
    cambios: list[list[dict[str, Any]]]  # los de cada punto
    cumplen: list[bool]
    elegido: int | None
    spread_nuevos: float | None  # el que se les da a los ratings que pasan a aprobarse


def cortes_de_rating(contenido: Mapping[str, Any]) -> tuple[list[dict[str, Any]], float | None]:
    """Todos los cortes posibles de la política, del más estricto al más permisivo. Un rating que pasa a
    aprobarse recibe el spread más alto de los aprobados, como la X usa el de la E (decisión de 2026-12-06)."""
    politica = contenido.get("politica") or {}
    spreads = dict(politica.get("spread_por_rating") or {})
    rechazados = list(politica.get("rechazar_ratings") or [])
    derivados = set(politica.get("derivar_ratings") or [])
    escala = sorted((set(spreads) | set(rechazados)) - derivados)
    spread_nuevo = max(spreads.values()) if spreads else None
    puntos = []
    for i in range(1, len(escala) + 1):
        rechazar = escala[i:]
        etiqueta = f"rechaza desde {escala[i]}" if rechazar else "no rechaza ningún rating"
        if sorted(rechazar) == sorted(rechazados):
            puntos.append({"etiqueta": f"{etiqueta} (vigente)", "cambios": []})
            continue
        cambios = [{"op": "poner", "ruta": "politica.rechazar_ratings", "valor": rechazar}]
        nuevos = {r: spread_nuevo for r in escala if r not in rechazar and r not in spreads}
        if nuevos:
            cambios.append({"op": "poner", "ruta": "politica.spread_por_rating", "valor": spreads | nuevos})
        puntos.append({"etiqueta": etiqueta, "cambios": cambios})
    return puntos, spread_nuevo


def proponer(flujo: str, restriccion: Mapping[str, Any], datos: DatosDelChat) -> Propuesta:
    puntos, spread = cortes_de_rating(datos.contenido_reglas(flujo))
    curva = datos.curva(flujo, [], puntos)
    metrica = restriccion["metrica"]

    def cumple(libro) -> bool:
        valor = libro.tasa_aprobacion if metrica == "tasa_aprobacion" else getattr(libro, metrica)
        if valor is None:
            return False
        return valor <= restriccion["maximo"] if "maximo" in restriccion else valor >= restriccion["minimo"]

    cumplen = [cumple(p.simulacion.candidata) for p in curva.puntos]
    candidatos = [i for i, ok in enumerate(cumplen) if ok]
    elegido = (
        max(candidatos, key=lambda i: (curva.puntos[i].simulacion.candidata.aprobadas, -i)) if candidatos else None
    )
    return Propuesta(flujo, dict(restriccion), curva, [p["cambios"] for p in puntos], cumplen, elegido, spread)


def resumen_evaluaciones(evaluaciones: Sequence[EvaluacionGuardada]) -> dict[str, Any]:
    """Lo que decidió el motor, por segmento: la última evaluación de cada solicitud."""
    resumen: dict[str, Any] = {}
    for segmento in sorted({g.evaluacion.solicitud.segmento for g in evaluaciones}):
        del_segmento = [g.evaluacion for g in evaluaciones if g.evaluacion.solicitud.segmento == segmento]
        aprobadas = [e for e in del_segmento if e.veredicto is Veredicto.APROBADO]
        motivos = Counter(
            m.split(":", 1)[0] for e in del_segmento if e.veredicto is not Veredicto.APROBADO for m in e.motivos
        )
        resumen[segmento] = {
            "solicitudes": len(del_segmento),
            "por_veredicto": dict(Counter(e.veredicto.value for e in del_segmento)),
            "tasa_aprobacion": round(len(aprobadas) / len(del_segmento), 4),
            "aprobadas_por_rating": conteo_por_rating(aprobadas),
            "aprobadas_por_modelo": dict(Counter(_modelo_de(e) for e in aprobadas)),
            "motivos_mas_frecuentes": dict(motivos.most_common(10)),
            "monto_pedido_promedio": round(sum(e.solicitud.monto for e in del_segmento) / len(del_segmento)),
            "monto_ofrecido_promedio": round(sum(e.oferta.monto for e in aprobadas if e.oferta) / len(aprobadas))
            if aprobadas
            else None,
            "versiones_de_reglas": dict(Counter(e.version_reglas for e in del_segmento)),
        }
    return resumen


def _modelo_de(evaluacion) -> str:
    return evaluacion.modelo or "sin modelo registrado"


# --- 3. explicar -----------------------------------------------------------------

SISTEMA_EXPLICAR = """\
Sos el agente de "Chat with your data" de un motor de decisión de riesgo crediticio para \
PyMEs y monotributistas argentinos. Le contestás a un analista de riesgo con el resultado de \
un análisis que ya se calculó.

Reglas:
- Cada número que escribas tiene que estar tal cual en el resultado (podés redondearlo o \
escribirlo en porcentaje o en millones). No sumes, restes, dividas ni estimes: las diferencias \
contra la vigente y las pendientes de una curva ya vienen calculadas \
(diferencias_candidata_menos_vigente, diferencias_contra_la_vigente, contra_el_punto_anterior, \
salen_sin_credito_real). Si una cifra no está, decí que no la tenés y qué análisis habría que correr. \
Un número que no está en el resultado se rechaza.
- Podés proponer un cambio de política solo si es una candidata que está en el resultado, con sus \
cifras. No publicás ni guardás nada: una simulación nunca cambia las reglas vigentes; si al \
analista le sirve, la guarda como borrador con el botón y la publica desde Backoffice.
- Monitoreo: la PD es al horizonte del modelo que decidió (12 meses el scorecard, 6 el modelo \
de la Central) y casi ningún crédito tiene esa historia, así que cada crédito aporta su PD \
llevada a los meses observados (hazard constante), y el default se mide dentro de ese mismo \
horizonte. pd_12m_promedio está llevada a 12 meses para comparar modelos. O/E mayor que 1 es \
que el modelo subestima el riesgo, y es señal solo si el piso del \
intervalo supera 1: lo dice senal_de_subestimacion de cada corte. Si es false, no digas que \
es significativo ni una señal, de ninguna manera. La mora temprana (30+ días en 3 meses) anticipa el deterioro de las \
cohortes nuevas.
- Monitoreo por modelo: con un split, cada solicitante cae al azar en un modelo, así que se \
pueden comparar. calibracion_de_la_pd dice si la PD de cada uno está calibrada (O/E a su \
horizonte). default_ventana_comun mide a todos en la misma ventana y compara cada modelo junto \
con su política (cada uno aprueba con sus reglas), no solo cómo ordena. Si los intervalos se \
superponen, decí que todavía no alcanza para elegir uno; no declares un ganador.
- Los ratings son de la escala de cada modelo (por_rating trae el modelo): la A de un modelo no es \
la A de otro, así que no los compares ni los sumes entre modelos.
- Simulación: el motor se volvió a correr sobre los datos ya consultados, sin consultar \
fuentes. Las solicitudes "no evaluables" necesitaban una fuente que no se consultó en su \
momento y quedaron fuera de la comparación: mencionalas si son muchas. Al promover un modelo, \
las solicitudes de los otros brazos que no tienen sus fuentes pagas (p. ej. el bureau del \
scorecard) quedan no evaluables: la comparación es solo sobre las que sí tienen, y decilo. Las \
que cambian son las de los otros brazos: en el brazo del modelo promovido nada cambia. De "los que salen" hay \
default real observado si tuvieron crédito. "Los que entran" nunca tuvieron crédito: solo hay \
PD estimada, y decilo. Las PD de la simulación están llevadas a 12 meses. La PD corregida \
multiplica la del modelo por el O/E de su rating en el monitoreo, solo si ese O/E es \
significativo (IC 95 % sin el 1); si no, el factor es 1 y la PD queda como está. Los cambios de una \
simulación son acumulativos: si al sumar un cambio el \
resultado es igual al de la simulación anterior, ese cambio no afecta a ninguna solicitud de \
la base; decilo así.
- Curva: cada punto es una candidata sobre las mismas solicitudes. Describí el intercambio entre \
aprobación y PD corregida de lo aprobado y dónde cambia la pendiente, con las cifras de \
contra_el_punto_anterior. Si el analista te pide un corte, podés proponer un punto de la curva y \
decir por qué. De las que salen en cada punto hay default real si tuvieron crédito \
(salen_con_credito_real); las que entran nunca lo tuvieron. Si dos puntos dan lo mismo, el cambio \
entre ellos no afecta a ninguna solicitud de la base.
- Propuesta: el código ya eligió el corte que más aprueba cumpliendo la restricción (propuesta y \
cambios_propuestos). Explicá cuál es, con su aprobación y su PD, y que los ratings que pasan a \
aprobarse usan como referencia el spread más alto de los aprobados. Si propuesta es null, ningún \
corte cumple: decilo. Si propuesta_es_la_vigente, no hace falta cambiar el corte.
- Escribí en español rioplatense, claro y concreto, en texto plano (sin markdown), en pocas \
frases o viñetas con "- "."""

PROMPT_EXPLICAR = """\
Análisis: {analisis}
Resultado:
{resultado}

Conversación previa:
{historial}

Pregunta del analista:
{pregunta}
{correccion}
Respondé la pregunta con el resultado."""


def explicar(
    pregunta: str,
    historial: Sequence[Turno],
    plan: Plan,
    datos: dict[str, Any] | None,
    cliente: ClienteClaude,
    sueltas: Sequence[str] = (),
) -> str:
    correccion = (
        f"\nUna versión anterior de tu respuesta tenía cifras que no están en el resultado: {', '.join(sueltas)}. "
        "Escribí la respuesta de nuevo citando solo cifras del resultado. El analista no vio esa versión: "
        "no la menciones ni digas que corregiste algo.\n"
        if sueltas
        else ""
    )
    prompt = PROMPT_EXPLICAR.format(
        analisis=json.dumps(plan.a_dict(), ensure_ascii=False),
        resultado=json.dumps(datos, ensure_ascii=False, separators=(",", ":")) if datos else "(no hay resultado)",
        historial=_historial(historial, con_plan=False),
        pregunta=pregunta,
        correccion=correccion,
    )
    return cliente.completar(prompt, [], SISTEMA_EXPLICAR).strip()


def control_de_unidades(plan: Plan, pregunta: str) -> str | None:
    """Si la pregunta dice "N %" y un cambio pone una fracción que no es N/100, es casi seguro un error
    de unidades (12 % puesto como 0,01): se rechaza el pedido para que se vuelva a planificar."""
    porcentajes = [float(n.replace(",", ".")) for n in re.findall(r"(\d+(?:[.,]\d+)?)\s*%", pregunta)]
    if not porcentajes:
        return None
    operaciones = list(plan.cambios) + [op for p in plan.puntos for op in (p.get("cambios") or [])]
    for op in operaciones:
        valor = op.get("valor")
        if op.get("op") != "poner" or isinstance(valor, bool) or not isinstance(valor, int | float):
            continue
        if 0 < valor <= 1 and not any(abs(valor - p / 100) < 1e-9 or abs(valor - p) < 1e-9 for p in porcentajes):
            esperado = " o ".join(f"{p / 100:g}" for p in porcentajes)
            return (
                f"{op.get('ruta')} quedó en {valor:g}, pero la pregunta habla de "
                f"{' y '.join(f'{p:g} %' for p in porcentajes)}: "
                f"en las reglas un porcentaje va como fracción ({esperado})"
            )
    return None


def respaldo(pregunta: str, historial: Sequence[Turno], plan: Plan, datos: Mapping[str, Any] | None) -> set[float]:
    """Los números que el texto puede citar: los del resultado, el pedido, la pregunta y la conversación."""
    return cifras.valores(datos, plan.a_dict(), pregunta, [t.texto for t in historial])


def encabezado(plan: Plan, resultado: Any) -> str:
    """Qué se simuló, escrito por código: así un pedido mal interpretado se ve antes que la explicación."""
    if isinstance(resultado, Simulacion) and resultado.cambios:
        cambios = "; ".join(
            f"{c.que}: {c.antes} → {c.despues}" if c.antes is not None or c.despues is not None else c.que
            for c in resultado.cambios
        )
        return f"Simulé: {cambios}.\n\n"
    return ""


# --- los tres pasos ----------------------------------------------------------------


def responder(pregunta: str, historial: Sequence[Turno], datos: DatosDelChat, cliente: ClienteClaude) -> Respuesta:
    """Interpreta, ejecuta y explica. Si el pedido falla (un cambio que no se puede aplicar,
    reglas inválidas), le pide al agente que lo corrija una vez."""
    plan = planificar(pregunta, historial, datos, cliente)
    if unidades := control_de_unidades(plan, pregunta):
        plan = planificar(pregunta, historial, datos, cliente, error=unidades)
    resultado, error = None, None
    for intento in range(2):
        try:
            resultado = ejecutar(plan, datos)
            error = None
            break
        except (CambioInvalido, ReglasInvalidas, SinCambios) as e:
            error = str(e)
            if intento == 0:
                plan = planificar(pregunta, historial, datos, cliente, error=error)
        except CarteraInvalida as e:
            error = f"no se pudo leer la cartera: {e}"
            break
    contexto = a_datos(resultado) if resultado is not None else ({"error": error} if error else None)
    if plan.analisis == "ninguno" and plan.motivo:
        contexto = {"sin_analisis": plan.motivo}
    return _explicar_validado(pregunta, historial, plan, resultado, error, contexto, cliente)


def _explicar_validado(
    pregunta: str,
    historial: Sequence[Turno],
    plan: Plan,
    resultado: Any,
    error: str | None,
    contexto: dict[str, Any] | None,
    cliente: ClienteClaude,
    respaldo_extra: Sequence[float] = (),
) -> Respuesta:
    """Explica y controla las cifras: si hay alguna sin respaldo, pide reescribir una vez; si sigue, el
    texto sale con un aviso (y la pantalla no ofrece guardar el borrador)."""
    permitidas = respaldo(pregunta, historial, plan, contexto) | set(respaldo_extra)
    texto = explicar(pregunta, historial, plan, contexto, cliente)
    if sueltas := cifras.sin_respaldo(texto, permitidas):
        texto = explicar(pregunta, historial, plan, contexto, cliente, sueltas)
        sueltas = cifras.sin_respaldo(texto, permitidas)
    aviso = f"Estas cifras no salen del resultado calculado: {', '.join(sueltas)}" if sueltas else None
    return Respuesta(encabezado(plan, resultado) + texto, plan, resultado, error, contexto or {}, aviso)


def a_datos(resultado: Informe | Simulacion | Curva | dict[str, Any]) -> dict[str, Any]:
    """El resultado como JSON para el agente, con los cocientes ya calculados y redondeados."""
    if isinstance(resultado, Informe):
        return _informe(resultado)
    if isinstance(resultado, Simulacion):
        return _simulacion(resultado)
    if isinstance(resultado, Curva):
        return _curva(resultado)
    if isinstance(resultado, Propuesta):
        return _propuesta(resultado)
    return resultado


def _grupo(g: Grupo) -> dict[str, Any]:
    return {
        "corte": g.clave,
        "creditos": g.creditos,
        "meses_observados_promedio": round(g.meses_promedio, 1),
        "pd_12m_promedio": round(g.pd_12m, 4),
        "default_esperado": round(g.esperados, 1),
        "default_observado": g.observados,
        "o_sobre_e": round(g.ratio, 2) if g.ratio is not None else None,
        "ic95_o_sobre_e": [round(x, 2) for x in g.ic] if g.ic else None,
        # calculado acá para que el texto no lo interprete del intervalo (ADR 0001)
        "senal_de_subestimacion": bool(g.ic and g.ic[0] > 1),
        "mora_temprana": round(g.tasa_mora_temprana, 4) if g.tasa_mora_temprana is not None else None,
        "mora_temprana_creditos": g.mora_temprana_base,
        "estado": g.estado,
    }


def _modelo(m: ResumenModelo) -> dict[str, Any]:
    return {
        "modelo": m.clave,
        "llegaron_al_modelo": m.evaluadas,
        "aprobadas": m.aprobadas,
        "derivadas": m.derivadas,
        "rechazadas": m.rechazadas,
        "tasa_aprobacion": round(m.tasa_aprobacion, 4) if m.tasa_aprobacion is not None else None,
        "calibracion_de_la_pd": _grupo(m.calibracion),
        "default_ventana_comun": {
            "meses": m.meses_comparables,
            "creditos_con_la_ventana_completa": m.maduros,
            "defaults": m.defaults,
            "tasa": round(m.tasa_default, 4) if m.tasa_default is not None else None,
            "ic95": [round(x, 4) for x in m.ic_default] if m.ic_default else None,
        },
    }


def _informe(informe: Informe) -> dict[str, Any]:
    return {
        "corte_de_la_cartera": informe.corte.isoformat() if informe.corte else None,
        "embudo": asdict(informe.embudo),
        "total": _grupo(informe.total),
        "por_rating": [_grupo(g) | {"modelo": g.modelo} for g in informe.por_rating],
        "por_cohorte_de_desembolso": [_grupo(g) for g in informe.por_cohorte],
        "por_segmento": [_grupo(g) for g in informe.por_segmento],
        "por_version_de_reglas": [_grupo(g) for g in informe.por_version],
        "por_modelo": [_modelo(m) for m in informe.por_modelo],
        "por_rating_y_cohorte": {
            clave_rating(m, r): [_grupo(g) for g in gs] for (m, r), gs in informe.por_rating_cohorte.items()
        },
        "alertas": [asdict(a) for a in informe.alertas],
    }


def _simulacion(s: Simulacion) -> dict[str, Any]:
    def redondear(valor: Any) -> Any:
        if isinstance(valor, float):
            return round(valor, 4)
        if isinstance(valor, dict):
            return {k: redondear(v) for k, v in valor.items()}
        return valor

    def libro(libro) -> dict[str, Any]:
        datos = redondear(asdict(libro))
        datos["tasa_aprobacion"] = round(libro.tasa_aprobacion, 4) if libro.tasa_aprobacion is not None else None
        return datos

    def movimiento(m) -> dict[str, Any]:
        return {
            "solicitudes": m.solicitudes,
            "pd_promedio": redondear(m.pd_promedio),
            "pd_corregida_promedio": redondear(m.pd_corregida_promedio),
            "con_credito_real": _grupo(m.con_credito) if m.con_credito else None,
        }

    return {
        "flujo": s.flujo,
        "cambios_respecto_de_la_vigente": [asdict(c) for c in s.cambios],
        "vigente": libro(s.vigente),
        "candidata": libro(s.candidata),
        "diferencias_candidata_menos_vigente": _diferencias(s.vigente, s.candidata),
        "salen_sin_credito_real": s.salen.solicitudes - (s.salen.con_credito.creditos if s.salen.con_credito else 0),
        "veredictos_vigente_a_candidata": [
            {"vigente": a, "candidata": b, "solicitudes": n} for (a, b), n in s.matriz.items()
        ],
        "salen": movimiento(s.salen),
        "entran": movimiento(s.entran),
        "no_evaluables_por_fuente_no_consultada": s.no_evaluables,
        "factores_de_correccion_o_sobre_e": redondear(s.factores),
    }


def _curva(curva: Curva) -> dict[str, Any]:
    def punto(etiqueta: str, simulacion: Simulacion | None, libro) -> dict[str, Any]:
        datos = {
            "etiqueta": etiqueta,
            "aprobadas": libro.aprobadas,
            "tasa_aprobacion": _redondo(libro.tasa_aprobacion),
            "monto": round(libro.monto),
            "pd_promedio": _redondo(libro.pd_promedio),
            "pd_corregida_promedio": _redondo(libro.pd_corregida_promedio),
            "defaults_esperados": round(libro.aprobadas * libro.pd_corregida_promedio, 1)
            if libro.pd_corregida_promedio is not None
            else None,
            "aprobadas_por_rating": libro.aprobadas_por_rating,
        }
        if simulacion is not None:
            datos["cambios_respecto_de_la_vigente"] = [asdict(c) for c in simulacion.cambios]
            datos["salen"] = simulacion.salen.solicitudes
            datos["salen_con_credito_real"] = (
                _grupo(simulacion.salen.con_credito) if simulacion.salen.con_credito else None
            )
            datos["entran"] = simulacion.entran.solicitudes
        return datos

    puntos = [punto(p.etiqueta, p.simulacion, p.simulacion.candidata) for p in curva.puntos]
    for p, datos in zip(curva.puntos, puntos, strict=True):
        datos["diferencias_contra_la_vigente"] = _diferencias(curva.vigente, p.simulacion.candidata)
    _pendientes(curva, puntos)
    return {
        "flujo": curva.flujo,
        "evaluadas": curva.vigente.evaluadas,
        "vigente": punto(curva.vigente.reglas, None, curva.vigente),
        "puntos": puntos,
        "no_evaluables_por_fuente_no_consultada": curva.no_evaluables,
        "factores_de_correccion_o_sobre_e": {k: round(v, 4) for k, v in curva.puntos[0].simulacion.factores.items()},
    }


def _diferencias(antes, despues) -> dict[str, Any]:
    """Las restas que el agente no tiene que hacer: candidata menos vigente, ya redondeadas."""

    def puntos(a: float | None, b: float | None, decimales: int) -> float | None:
        return round((b - a) * 100, decimales) if a is not None and b is not None else None

    return {
        "aprobadas": despues.aprobadas - antes.aprobadas,
        "derivadas": despues.derivadas - antes.derivadas,
        "rechazadas": despues.rechazadas - antes.rechazadas,
        "tasa_aprobacion_en_puntos": puntos(antes.tasa_aprobacion, despues.tasa_aprobacion, 1),
        "monto": round(despues.monto - antes.monto),
        "monto_en_millones": round((despues.monto - antes.monto) / 1e6, 1),
        "monto_variacion_porcentual": round((despues.monto / antes.monto - 1) * 100, 1) if antes.monto else None,
        "pd_promedio_en_puntos": puntos(antes.pd_promedio, despues.pd_promedio, 2),
        "pd_corregida_en_puntos": puntos(antes.pd_corregida_promedio, despues.pd_corregida_promedio, 2),
    }


def _pendientes(curva: Curva, puntos: list[dict[str, Any]]) -> None:
    """Cuánta aprobación se gana o se pierde por punto de PD corregida entre puntos vecinos, ordenados
    por aprobación (de lo más estricto a lo más permisivo)."""
    orden = sorted(range(len(puntos)), key=lambda i: curva.puntos[i].simulacion.candidata.aprobadas)
    for anterior, actual in zip(orden, orden[1:], strict=False):
        a, b = curva.puntos[anterior].simulacion.candidata, curva.puntos[actual].simulacion.candidata
        if a.pd_corregida_promedio is None or b.pd_corregida_promedio is None:
            continue
        delta_pd = (b.pd_corregida_promedio - a.pd_corregida_promedio) * 100
        puntos[actual]["contra_el_punto_anterior"] = {
            "punto_anterior": curva.puntos[anterior].etiqueta,
            "aprobadas": b.aprobadas - a.aprobadas,
            "pd_corregida_en_puntos": round(delta_pd, 2),
            "aprobadas_por_punto_de_pd": round((b.aprobadas - a.aprobadas) / delta_pd)
            if abs(delta_pd) > 1e-9
            else None,
        }


def _propuesta(p: Propuesta) -> dict[str, Any]:
    curva = _curva(p.curva)
    for datos, cumple in zip(curva["puntos"], p.cumplen, strict=True):
        datos["cumple_la_restriccion"] = cumple
    elegido = curva["puntos"][p.elegido] if p.elegido is not None else None
    return {
        "flujo": p.flujo,
        "objetivo": "aprobar lo más posible cumpliendo la restricción",
        "restriccion": p.restriccion,
        "propuesta": elegido["etiqueta"] if elegido else None,
        "propuesta_es_la_vigente": bool(elegido) and not p.cambios[p.elegido],
        "cambios_propuestos": p.cambios[p.elegido] if p.elegido is not None else None,
        "spread_de_los_ratings_que_pasan_a_aprobarse": p.spread_nuevos,
        "curva": curva,
    }


def _redondo(valor: float | None) -> float | None:
    return round(valor, 4) if valor is not None else None


def _historial(historial: Sequence[Turno], con_plan: bool) -> str:
    lineas = []
    for t in historial:
        lineas.append(f"{t.rol}: {t.texto}")
        if con_plan and t.plan:
            lineas.append(f"(pedido: {json.dumps(t.plan, ensure_ascii=False)})")
    return "\n".join(lineas) or "(ninguna)"


def huella_prompts() -> str:
    """Identifica los prompts que respondieron, para el registro de uso y la eval."""
    partes = (SISTEMA_PLAN, PROMPT_PLAN, SISTEMA_EXPLICAR, PROMPT_EXPLICAR)
    return hashlib.sha256("\n".join(partes).encode()).hexdigest()[:12]
