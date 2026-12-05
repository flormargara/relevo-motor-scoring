"""Simulador de políticas: el motor con reglas candidatas sobre lo ya consultado (parte del chat, ADR 0008).

Vuelve a correr el motor sobre la última evaluación de cada solicitud de un flujo, dos
veces: con las reglas vigentes y con las candidatas. Nunca consulta una fuente (no tiene
costo) ni escribe nada: usa los snapshots que se guardaron al evaluar. Si una regla
candidata necesita una fuente que en su momento no se consultó (por ejemplo, una paga que
la evaluación original no llegó a pedir), la solicitud queda *no evaluable* y sale de la
comparación; se informa cuántas son y por qué fuente.

Compara las dos políticas en:

- **Volumen**: aprobadas, derivadas, rechazadas, tasa de aprobación y monto ofrecido.
- **Riesgo esperado a 12 meses** de lo aprobado, con la PD del modelo que decide y con la PD
  corregida por el O/E que el monitoreo mide en cada rating de cada modelo (el modelo puede
  estar descalibrado). Solo se corrige con un O/E significativo (IC 95 % sin el 1); si no, la
  PD queda como está. Es una estimación: vale igual para las dos políticas. Una PD a otro
  horizonte (el modelo de la Central es a 6 meses) se lleva a 12 con hazard constante, para
  que las dos políticas se comparen en la misma escala.
- **Los que salen** (aprobados hoy que la candidata no aprueba): de los que tuvieron
  crédito, su default real observado.
- **Los que entran** (no aprobados hoy que la candidata aprueba): no tuvieron crédito, así
  que no hay mora observada; solo la PD estimada, con y sin corrección.

La **curva** corre varias candidatas a la vez (por ejemplo, el mismo corte en varios valores) para
ver aprobación contra riesgo esperado. Todas se comparan sobre las mismas solicitudes: una que
alguna candidata no puede evaluar sale de todas.
"""

from __future__ import annotations

import copy
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from relevo.cartera import HORIZONTE_MESES, RegistroCartera, pd_a_horizonte
from relevo.consultor import NoDisponible, ResultadoFuente, Snapshot
from relevo.diff_reglas import Cambio
from relevo.dominio import Evaluacion, Veredicto
from relevo.monitoreo import Grupo, calcular, clave_rating, conteo_por_rating, intervalo_poisson
from relevo.motor import evaluar
from relevo.reglas import Reglas
from relevo.repositorio import EvaluacionGuardada, Otorgada

NO_CONSULTADA = "no se consultó en la evaluación original (el simulador no consulta fuentes)"


class ConsultorDeSnapshots:
    """``Consultor`` que responde con los snapshots de una evaluación guardada y anota las
    fuentes que se le piden y no tiene."""

    def __init__(self, snapshots: Iterable[Snapshot]):
        self._resultados = {s.fuente: s.resultado for s in snapshots}
        self.faltantes: list[str] = []

    def es_paga(self, fuente: str) -> bool:
        """Para los modelos que no deciden (sombra y los otros del split): una fuente que no se consultó
        en su momento cuenta como paga, así no la piden y no dejan la solicitud afuera (en la app nunca
        disparan una fuente paga; acá no se puede consultar ninguna)."""
        return fuente not in self._resultados

    def variables(self, fuente: str) -> ResultadoFuente:
        if fuente in self._resultados:
            return self._resultados[fuente]
        self.faltantes.append(fuente)
        return NoDisponible(NO_CONSULTADA)

    def snapshots(self) -> list[Snapshot]:
        return []


@dataclass(frozen=True)
class Libro:
    """Lo que aprueba una política."""

    reglas: str
    evaluadas: int
    aprobadas: int
    derivadas: int
    rechazadas: int
    monto: float  # suma de las ofertas aprobadas
    pd_promedio: float | None  # del scorecard, de las aprobadas
    pd_corregida_promedio: float | None  # con el O/E del monitoreo
    aprobadas_por_rating: dict[str, int]

    @property
    def tasa_aprobacion(self) -> float | None:
        return self.aprobadas / self.evaluadas if self.evaluadas else None


@dataclass(frozen=True)
class Movimiento:
    """Solicitudes que cambian de aprobada a no aprobada, o al revés."""

    solicitudes: int
    pd_promedio: float | None
    pd_corregida_promedio: float | None
    con_credito: Grupo | None  # las que tuvieron un crédito real, con su default observado


@dataclass(frozen=True)
class Simulacion:
    flujo: str
    vigente: Libro
    candidata: Libro
    cambios: list[Cambio]
    matriz: dict[tuple[str, str], int]  # (veredicto vigente, veredicto candidata) -> solicitudes
    salen: Movimiento
    entran: Movimiento
    no_evaluables: dict[str, int]  # fuente no consultada -> solicitudes
    factores: dict[str, float]  # O/E por modelo y rating con que se corrige la PD (1 si no es significativo)


@dataclass(frozen=True)
class Punto:
    etiqueta: str
    simulacion: Simulacion


@dataclass(frozen=True)
class Curva:
    """Varias candidatas sobre las mismas solicitudes; el vigente es el mismo en todos los puntos."""

    flujo: str
    puntos: list[Punto]

    @property
    def vigente(self) -> Libro:
        return self.puntos[0].simulacion.vigente

    @property
    def no_evaluables(self) -> dict[str, int]:
        return self.puntos[0].simulacion.no_evaluables


MAXIMO_PUNTOS = 8


@dataclass(frozen=True)
class _Corrida:
    solicitud_id: str
    vigente: Evaluacion
    candidata: Evaluacion


def simular(
    flujo: str,
    casos: Iterable[EvaluacionGuardada],
    vigente: Reglas,
    candidata: Reglas,
    cambios: list[Cambio],
    otorgadas: Iterable[Otorgada],
    registros: Iterable[RegistroCartera],
) -> Simulacion:
    return simular_varias(flujo, casos, vigente, [(candidata, cambios)], otorgadas, registros)[0]


def curva(
    flujo: str,
    casos: Iterable[EvaluacionGuardada],
    vigente: Reglas,
    puntos: Sequence[tuple[str, Reglas, list[Cambio]]],
    otorgadas: Iterable[Otorgada],
    registros: Iterable[RegistroCartera],
) -> Curva:
    candidatas = [(reglas, cambios) for _, reglas, cambios in puntos]
    simulaciones = simular_varias(flujo, casos, vigente, candidatas, otorgadas, registros)
    return Curva(flujo, [Punto(etiqueta, s) for (etiqueta, _, _), s in zip(puntos, simulaciones, strict=True)])


def simular_varias(
    flujo: str,
    casos: Iterable[EvaluacionGuardada],
    vigente: Reglas,
    candidatas: Sequence[tuple[Reglas, list[Cambio]]],
    otorgadas: Iterable[Otorgada],
    registros: Iterable[RegistroCartera],
) -> list[Simulacion]:
    """Cada candidata contra la vigente, todas sobre las mismas solicitudes: las que todas pueden evaluar."""
    otorgadas = list(otorgadas)
    registros = list(registros)
    factores = factores_de_correccion(calcular(otorgadas, registros).por_rating)

    # Una fuente que piden solo los modelos en sombra no deja la solicitud afuera: la sombra no decide,
    # y los snapshots de antes de agregarla no la tienen.
    deciden = set(replace(vigente, sombra=()).fuentes)
    for reglas, _ in candidatas:
        deciden |= set(replace(reglas, sombra=()).fuentes)
    corridas: list[list[_Corrida]] = [[] for _ in candidatas]
    no_evaluables: Counter[str] = Counter()
    for caso in casos:
        evaluacion = caso.evaluacion
        consultor = ConsultorDeSnapshots(evaluacion.snapshots)
        con_vigente = evaluar(evaluacion.solicitud, vigente, consultor)
        con_candidatas = [evaluar(evaluacion.solicitud, reglas, consultor) for reglas, _ in candidatas]
        faltantes = [f for f in consultor.faltantes if f in deciden]
        if faltantes:
            no_evaluables.update(dict.fromkeys(faltantes, 1))
            continue
        for lista, con_candidata in zip(corridas, con_candidatas, strict=True):
            lista.append(_Corrida(caso.solicitud_id, con_vigente, con_candidata))
    return [
        _comparar(flujo, vigente, cambios, lista, dict(no_evaluables.most_common()), factores, otorgadas, registros)
        for (_, cambios), lista in zip(candidatas, corridas, strict=True)
    ]


def _comparar(
    flujo: str,
    vigente: Reglas,
    cambios: list[Cambio],
    corridas: list[_Corrida],
    no_evaluables: dict[str, int],
    factores: dict[str, float],
    otorgadas: list[Otorgada],
    registros: list[RegistroCartera],
) -> Simulacion:
    def libro(cual: str) -> Libro:
        evaluaciones = [getattr(c, cual) for c in corridas]
        aprobadas = [e for e in evaluaciones if _aprueba(e)]
        return Libro(
            reglas=vigente.id if cual == "vigente" else "candidata",
            evaluadas=len(evaluaciones),
            aprobadas=len(aprobadas),
            derivadas=sum(e.veredicto is Veredicto.DERIVAR for e in evaluaciones),
            rechazadas=sum(e.veredicto is Veredicto.RECHAZADO for e in evaluaciones),
            monto=sum(e.oferta.monto for e in aprobadas if e.oferta),
            pd_promedio=_promedio(_pd_12m(e) for e in aprobadas),
            pd_corregida_promedio=_promedio(_corregida(e, factores) for e in aprobadas),
            aprobadas_por_rating=conteo_por_rating(aprobadas),
        )

    otorgadas_por_id = {o.solicitud_id: o for o in otorgadas}

    def movimiento(seleccion: list[_Corrida], cual: str) -> Movimiento:
        evaluaciones = [getattr(c, cual) for c in seleccion]
        reales = [otorgadas_por_id[c.solicitud_id] for c in seleccion if c.solicitud_id in otorgadas_por_id]
        grupo = calcular(reales, registros).total if reales else None
        return Movimiento(
            solicitudes=len(seleccion),
            pd_promedio=_promedio(_pd_12m(e) for e in evaluaciones),
            pd_corregida_promedio=_promedio(_corregida(e, factores) for e in evaluaciones),
            con_credito=grupo if grupo and grupo.creditos else None,
        )

    return Simulacion(
        flujo=flujo,
        vigente=libro("vigente"),
        candidata=libro("candidata"),
        cambios=cambios,
        matriz=dict(Counter((c.vigente.veredicto.value, c.candidata.veredicto.value) for c in corridas)),
        salen=movimiento([c for c in corridas if _aprueba(c.vigente) and not _aprueba(c.candidata)], "vigente"),
        entran=movimiento([c for c in corridas if _aprueba(c.candidata) and not _aprueba(c.vigente)], "candidata"),
        no_evaluables=no_evaluables,
        factores=factores,
    )


def factores_de_correccion(por_rating: Iterable[Grupo]) -> dict[str, float]:
    """El O/E de cada rating de cada modelo (la A de un modelo no es la de otro), solo si es significativo:
    con datos suficientes y un IC 95 % que no incluye 1. Si no, 1 (la PD queda como está): un rating con
    0 defaults en pocos esperados da O/E 0, y no por eso su PD es 0. Para los ratings sin datos, el O/E
    de toda la cartera con datos, con la misma condición."""
    con_datos = [g for g in por_rating if g.estado != "pocos-datos" and g.ratio is not None]
    factores = {clave_rating(g.modelo, g.clave): g.ratio if _significativo(g.ic) else 1.0 for g in con_datos}
    esperados = sum(g.esperados for g in con_datos)
    observados = sum(g.observados for g in con_datos)
    if esperados and _significativo(intervalo_poisson(observados, esperados)):
        factores["*"] = observados / esperados
    return factores


def _significativo(ic: tuple[float, float] | None) -> bool:
    return ic is not None and (ic[0] > 1 or ic[1] < 1)


def _aprueba(evaluacion: Evaluacion) -> bool:
    return evaluacion.veredicto is Veredicto.APROBADO and evaluacion.oferta is not None


def _pd_12m(evaluacion: Evaluacion) -> float | None:
    """La PD llevada a 12 meses; las evaluaciones sin horizonte son del scorecard, a 12 meses."""
    if evaluacion.pd is None:
        return None
    return pd_a_horizonte(evaluacion.pd, evaluacion.horizonte_meses or HORIZONTE_MESES)


def _corregida(evaluacion: Evaluacion, factores: Mapping[str, float]) -> float | None:
    pd = _pd_12m(evaluacion)
    if pd is None:
        return None
    rating = evaluacion.rating or ""
    claves = (clave_rating(evaluacion.modelo, rating), clave_rating(None, rating), "*")
    factor = next((factores[c] for c in claves if c in factores), 1.0)
    return min(1.0, pd * factor)


def _promedio(valores: Iterable[float | None]) -> float | None:
    lista = [v for v in valores if v is not None]
    return sum(lista) / len(lista) if lista else None


# --- cambios a las reglas ------------------------------------------------------


class CambioInvalido(ValueError):
    """Una operación sobre las reglas que no se puede aplicar."""


SECCIONES = ("killers", "derivaciones")


def aplicar_cambios(contenido: Mapping, operaciones: Iterable[Mapping]) -> dict:
    """Aplica operaciones a una copia del contenido de las reglas. No valida las reglas que
    resultan (eso lo hace quien las use): solo que cada operación tenga sentido.

    - ``{"op": "poner", "ruta": "politica.rechazar_ratings", "valor": ["D", "E"]}``
    - ``{"op": "cambiar_regla", "seccion": "killers", "id": "...", "campos": {"condicion": "..."}}``
    - ``{"op": "agregar_regla", "seccion": "derivaciones", "regla": {"id": ..., "descripcion": ...,
      "condicion": ...}, "despues_de": "id opcional"}``
    - ``{"op": "quitar_regla", "seccion": "killers", "id": "..."}``
    - ``{"op": "promover_modelo", "modelo": "cendeu-pyme.1.0.0.json", "sombra": true}``: ese modelo (del
      split o de la sombra) pasa a decidir todas las solicitudes; los demás quedan en sombra (salvo
      ``"sombra": false``). Si tenía una política propia (``politica_por_modelo``), pasa a ser la política.
    """
    resultado = copy.deepcopy(dict(contenido))
    for operacion in operaciones:
        if not isinstance(operacion, Mapping):
            raise CambioInvalido(f"cada cambio tiene que ser un objeto, no {operacion!r}")
        match operacion.get("op"):
            case "poner":
                _poner(resultado, str(operacion.get("ruta", "")), operacion.get("valor"))
            case "cambiar_regla":
                regla = _regla(resultado, operacion)
                campos = operacion.get("campos")
                if not isinstance(campos, Mapping) or not campos:
                    raise CambioInvalido("cambiar_regla necesita los campos a cambiar")
                if "id" in campos:
                    raise CambioInvalido("el id de una regla no se cambia: quitala y agregá otra")
                regla.update(campos)
            case "agregar_regla":
                reglas = _seccion(resultado, operacion)
                nueva = operacion.get("regla")
                if not isinstance(nueva, Mapping) or not nueva.get("id"):
                    raise CambioInvalido("agregar_regla necesita una regla con id")
                if any(r.get("id") == nueva["id"] for r in reglas):
                    raise CambioInvalido(f"ya hay una regla {nueva['id']!r} en {operacion['seccion']}")
                posicion = len(reglas)
                if despues := operacion.get("despues_de"):
                    posicion = next((i + 1 for i, r in enumerate(reglas) if r.get("id") == despues), None)
                    if posicion is None:
                        raise CambioInvalido(f"no hay una regla {despues!r} en {operacion['seccion']}")
                reglas.insert(posicion, dict(nueva))
            case "quitar_regla":
                reglas = _seccion(resultado, operacion)
                reglas.remove(_regla(resultado, operacion))
            case "promover_modelo":
                _promover(resultado, operacion)
            case otra:
                raise CambioInvalido(f"operación desconocida: {otra!r}")
    return resultado


def _poner(contenido: dict, ruta: str, valor: object) -> None:
    partes = [p for p in ruta.split(".") if p]
    if not partes or partes[0] in SECCIONES:
        raise CambioInvalido(f"ruta inválida {ruta!r} (las reglas se cambian con cambiar_regla)")
    nodo = contenido
    for parte in partes[:-1]:
        if not isinstance(nodo.get(parte), dict):
            raise CambioInvalido(f"no existe {ruta!r} en las reglas")
        nodo = nodo[parte]
    nodo[partes[-1]] = valor


def _promover(contenido: dict, operacion: Mapping) -> None:
    """El campeón contra retador (ADR 0010): un modelo del split o de la sombra pasa a decidir el 100 %."""
    scorecard = contenido.get("scorecard")
    if not isinstance(scorecard, dict):
        raise CambioInvalido("las reglas no tienen scorecard")
    deciden = [b.get("modelo") for b in scorecard.get("split") or []] or [scorecard.get("modelo")]
    en_sombra = list(scorecard.get("sombra") or [])
    modelo = operacion.get("modelo")
    if modelo not in deciden + en_sombra:
        opciones = ", ".join(str(m) for m in deciden + en_sombra)
        raise CambioInvalido(f"{modelo!r} no está en el split ni en la sombra (se puede promover: {opciones})")
    if deciden == [modelo]:
        raise CambioInvalido(f"{modelo} ya decide todas las solicitudes")
    otros = [m for m in deciden + en_sombra if m != modelo]
    nuevo: dict = {"modelo": modelo}
    if operacion.get("sombra", True) and otros:
        nuevo["sombra"] = otros
    if "si_no_disponible" in scorecard:
        nuevo["si_no_disponible"] = scorecard["si_no_disponible"]
    contenido["scorecard"] = nuevo
    propias = contenido.pop("politica_por_modelo", None) or {}
    if modelo in propias:  # decide con la política que ya tenía en el split
        contenido["politica"] = propias[modelo]


def _seccion(contenido: dict, operacion: Mapping) -> list:
    seccion = operacion.get("seccion")
    if seccion not in SECCIONES:
        raise CambioInvalido(f"la sección tiene que ser killers o derivaciones, no {seccion!r}")
    return contenido.setdefault(seccion, [])


def _regla(contenido: dict, operacion: Mapping) -> dict:
    regla = next((r for r in _seccion(contenido, operacion) if r.get("id") == operacion.get("id")), None)
    if regla is None:
        raise CambioInvalido(f"no hay una regla {operacion.get('id')!r} en {operacion.get('seccion')}")
    return regla
