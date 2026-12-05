"""Monitoreo de cartera: PD esperada contra default observado (parte del chat, ADR 0008).

Cruza las evaluaciones que ofrecieron un crédito con lo que la entidad informa de su
cartera (``FuenteDeCartera``) y calcula, sin agente, los números que después explica el
chat. Todo es determinístico: el agente no hace cuentas (ADR 0001).

**Default esperado contra observado.** La PD de cada evaluación es al horizonte ``H`` del modelo
que decidió (12 meses el scorecard, 6 el modelo de ML de la Central), pero la cartera casi nunca
tiene ``H`` meses de historia. Cada crédito aporta lo que se esperaba a su propio horizonte
observado ``m`` (como mucho ``H``), suponiendo hazard constante:

    PD_m = 1 - (1 - PD_H) ** (m / H)

Se suman los defaults esperados (E) y los observados (O, 90+ días de mora dentro de los
primeros ``H`` meses, la misma definición que el modelo) y se compara ``O/E`` con un
intervalo de confianza de Poisson. Los créditos con menos de ``MESES_MINIMOS`` meses no
entran: todavía no pueden llegar a 90 días de mora.

**Mora temprana.** Créditos con 30+ días de mora en los primeros 3 meses, por cohorte de
desembolso. Anticipa el deterioro de las cohortes nuevas, que todavía no maduraron.

**Por modelo.** Con un split (ADR 0010), cada solicitante cae al azar en un modelo, así que los
modelos se pueden comparar entre sí. Por cada uno: qué decidió con las solicitudes que llegaron a
él, el O/E de los créditos que otorgó (si su PD está calibrada) y la tasa de default en una ventana
común, la del horizonte más corto entre los modelos, para que un modelo a 6 meses y otro a 12 se
midan igual. La tasa de default compara cada modelo junto con su política, no solo cómo ordena el
riesgo: cada uno aprueba con sus propias reglas.

No guarda nada: la cartera es de la entidad y se lee en cada consulta.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date

from relevo.cartera import DIAS_DEFAULT, RegistroCartera, pd_a_horizonte
from relevo.dominio import Evaluacion
from relevo.repositorio import DecisionesModelo, Otorgada

MESES_MINIMOS = 3  # antes no se puede llegar a 90 días de mora
MESES_MORA_TEMPRANA = 3
DIAS_MORA_TEMPRANA = 30
COHORTES_RECIENTES = 3  # las que se comparan contra las anteriores en la mora temprana
Z = 1.96  # intervalo del 95%


@dataclass(frozen=True)
class Umbrales:
    """Cuándo un O/E es alerta. Solo cuenta si el piso del intervalo supera 1 (no es ruido)."""

    amarillo: float = 1.2
    rojo: float = 1.5
    creditos_minimos: int = 30  # con menos créditos maduros, no se opina
    mora_temprana: float = 1.5  # cohortes recientes contra anteriores


UMBRALES = Umbrales()


@dataclass(frozen=True)
class Grupo:
    """Un corte de la cartera (todo, un rating, una cohorte, etc.)."""

    clave: str
    creditos: int  # desembolsados con al menos MESES_MINIMOS meses observados
    meses_promedio: float
    pd_12m: float  # promedio de la PD llevada a 12 meses (hazard constante), comparable entre modelos
    esperados: float  # E
    observados: int  # O
    ic: tuple[float, float] | None  # intervalo de O/E
    mora_temprana_base: int  # créditos con MESES_MORA_TEMPRANA meses observados
    mora_temprana: int  # de esos, los que tuvieron 30+ días de mora
    estado: str  # verde | amarillo | rojo | sobreestima | pocos-datos
    modelo: str | None = None  # en los cortes por rating: el modelo de esa escala (None: no se registró)

    @property
    def ratio(self) -> float | None:
        return self.observados / self.esperados if self.esperados else None

    @property
    def tasa_mora_temprana(self) -> float | None:
        return self.mora_temprana / self.mora_temprana_base if self.mora_temprana_base else None


@dataclass(frozen=True)
class ResumenModelo:
    """Un modelo de los que deciden: sus decisiones, la calibración de su PD y su default comparable."""

    clave: str
    evaluadas: int  # solicitudes que llegaron al modelo (última evaluación de cada una)
    aprobadas: int
    derivadas: int
    rechazadas: int
    calibracion: Grupo  # O/E de los créditos que otorgó, a su propio horizonte
    meses_comparables: int  # la ventana común a todos los modelos
    maduros: int  # créditos con la ventana común completa
    defaults: int  # de esos, los que llegaron a 90+ días de mora dentro de la ventana
    ic_default: tuple[float, float] | None

    @property
    def tasa_aprobacion(self) -> float | None:
        return self.aprobadas / self.evaluadas if self.evaluadas else None

    @property
    def tasa_derivacion(self) -> float | None:
        return self.derivadas / self.evaluadas if self.evaluadas else None

    @property
    def tasa_default(self) -> float | None:
        return self.defaults / self.maduros if self.maduros else None


@dataclass(frozen=True)
class Embudo:
    otorgadas: int
    informadas: int  # de las que la entidad informó algo
    convertidas: int
    desembolsadas: int


@dataclass(frozen=True)
class Alerta:
    nivel: str  # amarillo | rojo
    texto: str


@dataclass(frozen=True)
class Informe:
    corte: date | None  # el último mes informado por la entidad
    embudo: Embudo
    total: Grupo
    por_rating: list[Grupo]  # por modelo y rating: cada modelo tiene su escala
    por_cohorte: list[Grupo]  # mes de desembolso, de la más vieja a la más nueva
    por_segmento: list[Grupo]
    por_version: list[Grupo]
    por_rating_cohorte: dict[tuple[str | None, str], list[Grupo]]  # (modelo, rating) -> sus cohortes
    alertas: list[Alerta] = field(default_factory=list)
    por_modelo: list[ResumenModelo] = field(default_factory=list)


@dataclass(frozen=True)
class _Credito:
    otorgada: Otorgada
    registro: RegistroCartera

    @property
    def horizonte(self) -> int:
        return self.otorgada.horizonte_meses

    @property
    def meses(self) -> int:
        return min(self.registro.meses_observados(), self.horizonte)

    @property
    def esperado(self) -> float:
        return pd_a_horizonte(self.otorgada.pd, self.horizonte, self.meses)

    @property
    def pd_12m(self) -> float:
        return pd_a_horizonte(self.otorgada.pd, self.horizonte)

    @property
    def en_default(self) -> bool:
        return self.registro.en_default(self.horizonte, DIAS_DEFAULT)

    @property
    def cohorte(self) -> str:
        assert self.registro.desembolso is not None
        return self.registro.desembolso.fecha.strftime("%Y-%m")


SIN_MODELO = "sin registrar"  # créditos de evaluaciones que no guardaron el modelo que decidió


def clave_rating(modelo: str | None, rating: str) -> str:
    """Cómo se nombra un rating fuera del informe (factores del simulador, chat). Cada modelo tiene su
    escala: la A de uno no es la A de otro. Sin modelo registrado, el rating solo."""
    return f"{modelo} · {rating}" if modelo else rating


def conteo_por_rating(evaluaciones: Iterable[Evaluacion]) -> dict[str, int]:
    """Cuántas hay por rating; con más de un modelo, por modelo y rating, porque cada uno tiene su escala."""
    con_rating = [e for e in evaluaciones if e.rating]
    varios = len({e.modelo for e in con_rating}) > 1
    claves = Counter(clave_rating(e.modelo if varios else None, e.rating) for e in con_rating)
    return dict(sorted(claves.items()))


def calcular(
    otorgadas: Iterable[Otorgada],
    registros: Iterable[RegistroCartera],
    umbrales: Umbrales = UMBRALES,
    decisiones: Iterable[DecisionesModelo] = (),
) -> Informe:
    otorgadas = {o.solicitud_id: o for o in otorgadas}
    registros = [r for r in registros if r.solicitud_id in otorgadas]
    desembolsados = [_Credito(otorgadas[r.solicitud_id], r) for r in registros if r.desembolso]
    embudo = Embudo(
        otorgadas=len(otorgadas),
        informadas=len(registros),
        convertidas=sum(r.convertida for r in registros),
        desembolsadas=len(desembolsados),
    )
    corte = max((e.periodo for r in registros for e in r.estados), default=None)

    def cortar(clave: Callable[[_Credito], str], orden: Callable[[str], object] = str) -> list[Grupo]:
        grupos: dict[str, list[_Credito]] = defaultdict(list)
        for c in desembolsados:
            grupos[clave(c)].append(c)
        return [_grupo(k, grupos[k], umbrales) for k in sorted(grupos, key=orden)]

    # por modelo y rating: cada modelo tiene su escala, y la A de uno no es la A de otro
    por_escala: dict[tuple[str | None, str], list[_Credito]] = defaultdict(list)
    for c in desembolsados:
        por_escala[(c.otorgada.modelo, c.otorgada.rating)].append(c)
    escalas = sorted(por_escala, key=lambda k: (k[0] or "", k[1]))
    por_rating = [_grupo(r, por_escala[(m, r)], umbrales, modelo=m) for m, r in escalas]
    por_rating_cohorte = {
        (m, r): [
            _grupo(k, [c for c in por_escala[(m, r)] if c.cohorte == k], umbrales, modelo=m)
            for k in sorted({c.cohorte for c in por_escala[(m, r)]})
        ]
        for m, r in escalas
    }
    por_cohorte = cortar(lambda c: c.cohorte)
    por_modelo = _por_modelo(desembolsados, decisiones, umbrales)
    return Informe(
        corte=corte,
        embudo=embudo,
        total=_grupo("total", desembolsados, umbrales),
        por_rating=por_rating,
        por_cohorte=por_cohorte,
        por_segmento=cortar(lambda c: c.otorgada.segmento),
        por_version=cortar(lambda c: c.otorgada.version_reglas),
        por_rating_cohorte=por_rating_cohorte,
        alertas=sorted(
            _alertas_por_modelo(por_modelo) + _alertas(por_rating, por_rating_cohorte, umbrales),
            key=lambda a: a.nivel != "rojo",
        ),
        por_modelo=por_modelo,
    )


def _por_modelo(
    desembolsados: list[_Credito], decisiones: Iterable[DecisionesModelo], umbrales: Umbrales
) -> list[ResumenModelo]:
    por_clave = {d.modelo: d for d in decisiones}
    creditos: dict[str, list[_Credito]] = defaultdict(list)
    for c in desembolsados:
        creditos[c.otorgada.modelo or SIN_MODELO].append(c)
    ventana = min((c.horizonte for c in desembolsados), default=0)
    resumenes = []
    for clave in sorted(set(por_clave) | set(creditos)):
        d = por_clave.get(clave)
        maduros = [c for c in creditos[clave] if c.registro.meses_observados() >= ventana > 0]
        defaults = sum(c.registro.en_default(ventana, DIAS_DEFAULT) for c in maduros)
        resumenes.append(
            ResumenModelo(
                clave=clave,
                evaluadas=d.evaluadas if d else 0,
                aprobadas=d.aprobadas if d else 0,
                derivadas=d.derivadas if d else 0,
                rechazadas=d.rechazadas if d else 0,
                calibracion=_grupo(clave, creditos[clave], umbrales),
                meses_comparables=ventana,
                maduros=len(maduros),
                defaults=defaults,
                ic_default=intervalo_wilson(defaults, len(maduros)) if maduros else None,
            )
        )
    return resumenes


def _alertas_por_modelo(por_modelo: list[ResumenModelo]) -> list[Alerta]:
    if len(por_modelo) < 2:  # con un solo modelo, el O/E total ya lo dice
        return []
    return [
        Alerta(
            g.estado,
            f"Modelo {m.clave}: {g.observados} defaults observados contra {_d(g.esperados, 1)} esperados "
            f"(O/E {_d(g.ratio)}, IC 95% {_d(g.ic[0])}–{_d(g.ic[1])}). Su PD subestima el riesgo.",
        )
        for m in por_modelo
        if (g := m.calibracion).estado in ("amarillo", "rojo") and g.ic
    ]


def _grupo(clave: str, creditos: list[_Credito], umbrales: Umbrales, modelo: str | None = None) -> Grupo:
    maduros = [c for c in creditos if c.meses >= MESES_MINIMOS]
    esperados = sum(c.esperado for c in maduros)
    observados = sum(c.en_default for c in maduros)
    tempranos = [c for c in creditos if c.registro.meses_observados() >= MESES_MORA_TEMPRANA]
    ic = intervalo_poisson(observados, esperados) if esperados else None
    return Grupo(
        clave=clave,
        creditos=len(maduros),
        meses_promedio=sum(c.meses for c in maduros) / len(maduros) if maduros else 0.0,
        pd_12m=sum(c.pd_12m for c in maduros) / len(maduros) if maduros else 0.0,
        esperados=esperados,
        observados=observados,
        ic=ic,
        mora_temprana_base=len(tempranos),
        mora_temprana=sum(c.registro.peor_mora(MESES_MORA_TEMPRANA) >= DIAS_MORA_TEMPRANA for c in tempranos),
        estado=_estado(len(maduros), observados, esperados, ic, umbrales),
        modelo=modelo,
    )


def _estado(
    creditos: int, observados: int, esperados: float, ic: tuple[float, float] | None, umbrales: Umbrales
) -> str:
    if ic is None or creditos < umbrales.creditos_minimos:
        return "pocos-datos"
    ratio = observados / esperados
    if ic[0] > 1 and ratio > umbrales.rojo:
        return "rojo"
    if ic[0] > 1 and ratio > umbrales.amarillo:
        return "amarillo"
    if ic[1] < 1:
        return "sobreestima"
    return "verde"


def intervalo_poisson(observados: int, esperados: float, z: float = Z) -> tuple[float, float]:
    """Intervalo de O/E con la aproximación de Byar al intervalo exacto de Poisson."""
    if observados == 0:
        bajo = 0.0
    else:
        bajo = observados * (1 - 1 / (9 * observados) - z / (3 * math.sqrt(observados))) ** 3
    o = observados + 1
    alto = o * (1 - 1 / (9 * o) + z / (3 * math.sqrt(o))) ** 3
    return bajo / esperados, alto / esperados


def intervalo_wilson(casos: int, total: int, z: float = Z) -> tuple[float, float]:
    """Intervalo de Wilson para una proporción: se porta bien con pocos casos y tasas cerca de 0."""
    p = casos / total
    centro = (p + z**2 / (2 * total)) / (1 + z**2 / total)
    margen = z * math.sqrt(p * (1 - p) / total + z**2 / (4 * total**2)) / (1 + z**2 / total)
    return max(0.0, centro - margen), min(1.0, centro + margen)


def _alertas(
    por_rating: list[Grupo], por_rating_cohorte: dict[tuple[str | None, str], list[Grupo]], umbrales: Umbrales
) -> list[Alerta]:
    alertas = []
    varios = len({g.modelo for g in por_rating}) > 1
    de = (lambda m: f" de {m or SIN_MODELO}") if varios else (lambda m: "")
    for g in por_rating:
        if g.estado in ("amarillo", "rojo"):
            alertas.append(
                Alerta(
                    g.estado,
                    f"Rating {g.clave}{de(g.modelo)}: {g.observados} defaults observados contra "
                    f"{_d(g.esperados, 1)} esperados (O/E {_d(g.ratio)}, IC 95% {_d(g.ic[0])}–{_d(g.ic[1])}). "
                    "El modelo subestima el riesgo.",
                )
            )

    # orden, dentro de la escala de cada modelo: con la exposición de cada uno, un rating peor tiene que
    # defaultear más. Con menos de creditos_minimos no se opina, como en el O/E.
    for modelo in dict.fromkeys(g.modelo for g in por_rating):
        tasas = [
            (g.clave, g.pd_12m, g.observados / (g.creditos * g.meses_promedio / 12))
            for g in por_rating
            if g.modelo == modelo and g.creditos >= umbrales.creditos_minimos
        ]
        tasas.sort(key=lambda t: t[1])
        for (mejor, _, tasa_mejor), (peor, _, tasa_peor) in zip(tasas, tasas[1:], strict=False):
            if tasa_mejor > tasa_peor:
                alertas.append(
                    Alerta(
                        "amarillo",
                        f"Se rompe el orden{de(modelo)}: el rating {mejor} defaultea más que el {peor} "
                        f"({_pct(tasa_mejor)} contra {_pct(tasa_peor)} anualizado).",
                    )
                )

    for (modelo, rating), cohortes in por_rating_cohorte.items():
        if (alerta := _mora_temprana(f"{rating}{de(modelo)}", cohortes, umbrales)) is not None:
            alertas.append(alerta)

    alertas.sort(key=lambda a: a.nivel != "rojo")
    return alertas


def _mora_temprana(rating: str, cohortes: list[Grupo], umbrales: Umbrales) -> Alerta | None:
    """Cada una de las últimas cohortes con mora temprana medible contra todas las anteriores juntas,
    con un test de dos proporciones. De a una, porque el deterioro suele empezar en la más nueva y
    sumarla con otras lo diluye."""
    medibles = [g for g in cohortes if g.mora_temprana_base]
    if len(medibles) <= COHORTES_RECIENTES:
        return None
    recientes, anteriores = medibles[-COHORTES_RECIENTES:], medibles[:-COHORTES_RECIENTES]
    n0, x0 = sum(g.mora_temprana_base for g in anteriores), sum(g.mora_temprana for g in anteriores)
    p0 = x0 / n0
    deterioradas = [g for g in recientes if _peor_que(g.mora_temprana, g.mora_temprana_base, x0, n0, umbrales)]
    if not deterioradas or p0 == 0:
        return None
    detalle = ", ".join(f"{g.clave} ({_pct(g.tasa_mora_temprana)})" for g in deterioradas)
    return Alerta(
        "amarillo",
        f"Rating {rating}: sube la mora temprana (30+ días en {MESES_MORA_TEMPRANA} meses) en las cohortes "
        f"{detalle}, contra {_pct(p0)} de las anteriores. Puede ser un deterioro que todavía no llegó al default.",
    )


def _peor_que(x1: int, n1: int, x0: int, n0: int, umbrales: Umbrales) -> bool:
    p1, p0, p = x1 / n1, x0 / n0, (x0 + x1) / (n0 + n1)
    if p0 == 0 or p in (0, 1):
        return False
    z = (p1 - p0) / math.sqrt(p * (1 - p) * (1 / n0 + 1 / n1))
    return p1 / p0 > umbrales.mora_temprana and z > Z


def _d(valor: float, decimales: int = 2) -> str:
    """Con coma decimal, como el resto de la app."""
    return f"{valor:.{decimales}f}".replace(".", ",")


def _pct(valor: float) -> str:
    return f"{_d(valor * 100, 1)} %"
