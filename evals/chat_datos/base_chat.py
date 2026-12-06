"""Base sintética para la eval de "Chat with your data": evaluaciones y cartera inventadas.

    python evals/chat_datos/base_chat.py --destino /tmp/base-chat   # para mirarla a mano

No usa ``data/demo.sqlite``: esa base tiene CUIT reales de la Central de Deudores y se vuelve a
armar con cada extracción, así que sus números no sirven de respuesta conocida en el repo.

Pasa por el camino real: ``Servicio.alta`` y ``Servicio.evaluar`` con las reglas vigentes de
``rules/``, adapters que devuelven variables inventadas y la cartera de ``sintetico_cartera`` (con
su desvío plantado en el rating C) leída por ``CarteraEnArchivos``. Es determinística dada la
semilla: los mismos casos dan los mismos números en cada corrida.

Los CUIT son inventados (prefijo 30-99 / 20-99, con dígito verificador válido para que no salte
el killer de identificación). Uno puede coincidir por azar con uno real, pero ninguno llega al
agente: el chat solo ve agregados y la base se arma en un directorio temporal, nunca en el repo.
"""

from __future__ import annotations

import argparse
import math
import random
import sys
from collections import Counter
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from relevo.cartera import CarteraEnArchivos, escribir_en_archivos
from relevo.clientes_claude import ClienteClaude
from relevo.consultor import NoDisponible
from relevo.fuentes import FuenteCaida
from relevo.identificacion import es_valido
from relevo.repositorio import Repositorio
from relevo.servicio import Servicio
from relevo.sintetico_cartera import desvio_plantado, generar, otorgadas

SEMILLA = "evals-chat-datos-v1"
PYMES = 1500
MONOTRIBUTISTAS = 900
DESDE = date(2025, 7, 1)  # primera evaluación
DIAS = 365  # evaluaciones repartidas en un año
HASTA = date(2026, 11, 15)  # cierre de la cartera
# Escala del modelo de la Central (A–I, X aparte): topes de PD a 6 meses inventados, solo para
# repartir los ratings. El motor no recalcula el rating: lo toma del modelo.
TOPES_CENDEU = (("A", 0.004), ("B", 0.007), ("C", 0.011), ("D", 0.017), ("E", 0.026), ("F", 0.04), ("G", 0.06),
                ("H", 0.09), ("I", 1.0))  # fmt: skip


class FuenteSintetica:
    """Adapter que devuelve variables armadas de antemano. ``None`` es sin antecedentes."""

    def __init__(self, nombre: str, respuesta: dict[str, Any] | NoDisponible | None):
        self.nombre = nombre
        self.respuesta = respuesta

    def consultar(self, identificacion: str, timeout: float) -> Any:
        if isinstance(self.respuesta, NoDisponible):
            raise FuenteCaida(self.respuesta.motivo)
        return self.respuesta

    def traducir(self, crudo: Any) -> Any:
        from relevo.consultor import Disponible, SinAntecedentes

        return SinAntecedentes() if crudo is None else Disponible(crudo)


class FuentesProhibidas:
    """Las fuentes después de armar la base: el chat no puede consultar nada (usa datos ya consultados)."""

    def __init__(self) -> None:
        self.consultas: Counter = Counter()

    def __call__(self, guardada) -> Mapping[str, Any]:
        self.consultas["fabrica"] += 1
        raise AssertionError("el chat pidió consultar fuentes")


def cuit(prefijo: str, n: int) -> str:
    """CUIT inventado con dígito verificador válido."""
    for dv in range(10):
        numero = f"{prefijo}99{n:06d}{dv}"
        if es_valido(numero):
            return numero
    return cuit(prefijo, n + 500_000)  # sin dígito posible: otro número


def _rating(pd: float) -> str:
    return next(r for r, tope in TOPES_CENDEU if pd <= tope)


def _modelo_ml(segmento: str, z: float, rng: random.Random) -> dict[str, Any]:
    pd = 1 / (1 + math.exp(-(-4.3 + 1.1 * z + rng.gauss(0, 0.3))))
    rating = "X" if rng.random() < 0.03 else _rating(pd)
    version = f"cendeu-{segmento}@1.0.0"
    return {"modelos": {version: {"estado": "disponible", "pd": round(pd, 5), "rating": rating,
                                  "version": version, "periodo_datos": 202606}}}  # fmt: skip


def _cendeu(z: float, rng: random.Random) -> dict[str, Any] | None:
    if rng.random() < 0.07:
        return None  # sin antecedentes: deriva
    peor = 1 if z < 0.8 else (2 if z < 1.8 else rng.choice((2, 3, 4)))
    irregular = 0 if peor < 3 else rng.choice((80_000, 900_000, 3_000_000))
    deuda = round(rng.lognormvariate(16, 1))
    return {"identificacion_rechazada": False, "peor_situacion_12m": peor, "deuda_irregular_12m": irregular,
            "proporcion_irregular_12m": round(min(irregular / max(deuda, 1), 1), 4),
            "entidades_con_deuda": rng.randint(1, 5), "deuda_total": deuda}  # fmt: skip


def _solicitante(segmento: str, n: int, rng: random.Random) -> dict[str, Any]:
    z = rng.gauss(0, 1)  # riesgo latente
    fuentes: dict[str, Any] = {
        "propios": {"lista_negra": rng.random() < 0.01, "creditos_previos": 0},
        "cendeu": _cendeu(z, rng),
        "cheques": {"rechazados_impagos": 1 if rng.random() < 0.02 else 0},
        "bureau": {"score": max(400, min(950, round(720 - 90 * z + rng.gauss(0, 40))))},
        "badlar": {"tasa": 30.0},
        "modelo_ml": _modelo_ml(segmento, z, rng),
    }
    if segmento == "pyme":
        fuentes["igj"] = {"dada_de_baja": rng.random() < 0.01,
                          "antiguedad_anios": round(rng.choice((0.5, 2, 4, 8, 15, 25)) + rng.random(), 1)}  # fmt: skip
        fuentes["arca"] = {"inscripcion_vigente": rng.random() > 0.01}
        documentos = {"ventas_anuales": round(rng.lognormvariate(19, 0.8), -3),
                      "confianza_minima": 0.6 if rng.random() < 0.05 else 0.95}  # fmt: skip
        monto, plazo = round(rng.lognormvariate(16.5, 0.7), -4), rng.choice((12, 18, 24, 36))
    else:
        categoria, tope = rng.choice((("B", 9_000_000), ("D", 15_000_000), ("F", 25_000_000), ("H", 40_000_000)))
        fuentes["identidad"] = {"edad": rng.randint(20, 78)}
        fuentes["arca"] = {"inscripcion_vigente": rng.random() > 0.01, "categoria_monotributo": categoria,
                           "tope_facturacion": tope}  # fmt: skip
        documentos = {"categoria_monotributo": categoria, "antiguedad_actividad_anios": rng.choice((0.5, 2, 5, 10)),
                      "confianza_minima": 0.6 if rng.random() < 0.05 else 0.9}  # fmt: skip
        monto, plazo = round(rng.lognormvariate(14.5, 0.6), -4), rng.choice((6, 12, 18, 24))
    return {"fuentes": fuentes, "documentos": documentos, "monto": max(monto, 100_000), "plazo": plazo}


def construir(destino: Path, cliente: ClienteClaude | None = None) -> Servicio:
    """Arma la base en ``destino`` (``relevo.sqlite`` y ``cartera/``) y devuelve el servicio del chat."""
    if (destino / "relevo.sqlite").exists():
        raise FileExistsError(f"ya hay una base en {destino}: usar un directorio vacío")
    destino.mkdir(parents=True, exist_ok=True)
    repositorio = Repositorio(destino / "relevo.sqlite")
    reloj = {"ahora": datetime(2025, 1, 1)}
    solicitantes: dict[str, dict[str, Any]] = {}

    def adapters(guardada) -> Mapping[str, Any]:
        datos = solicitantes[guardada.id]
        fuentes = {n: FuenteSintetica(n, r) for n, r in datos["fuentes"].items()}
        fuentes["documentos"] = FuenteSintetica("documentos", dict(guardada.documentos))
        return fuentes

    servicio = Servicio(repositorio, adapters=adapters, ahora=lambda: reloj["ahora"], dormir=lambda _: None)
    for segmento, cantidad, prefijo in (("pyme", PYMES, "30"), ("monotributista", MONOTRIBUTISTAS, "20")):
        for n in range(cantidad):
            rng = random.Random(f"{SEMILLA}:{segmento}:{n}")
            datos = _solicitante(segmento, n, rng)
            id = f"sint-{segmento[:4]}-{n:04d}"
            solicitantes[id] = datos
            reloj["ahora"] = datetime.combine(DESDE + timedelta(days=rng.randrange(DIAS)), datetime.min.time())
            servicio.alta(cuit(prefijo, n), segmento, datos["monto"], datos["plazo"], documentos=datos["documentos"],
                          consentimiento=True, origen="sintetico", id=id)  # fmt: skip
            servicio.evaluar(id)
    registros = generar(otorgadas(repositorio), HASTA, desvios=[desvio_plantado(HASTA)])
    escribir_en_archivos(registros, destino / "cartera")
    return servicio_del_chat(destino, cliente)


def servicio_del_chat(destino: Path, cliente: ClienteClaude | None = None) -> Servicio:
    """El servicio sobre una base ya armada, como lo compone la app, sin fuentes que consultar."""
    return Servicio(
        Repositorio(destino / "relevo.sqlite"),
        adapters=FuentesProhibidas(),
        cliente_claude=cliente,
        cartera=CarteraEnArchivos(destino / "cartera"),
        ahora=lambda: datetime(2026, 11, 20, 10),
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--destino", type=Path, required=True)
    args = p.parse_args(argv)
    servicio = construir(args.destino)
    resumen = servicio.evaluaciones()
    print(f"{len(resumen)} evaluaciones en {args.destino}")
    print(Counter((g.evaluacion.solicitud.segmento, g.evaluacion.veredicto.value) for g in resumen))
    return 0


if __name__ == "__main__":
    sys.exit(main())
