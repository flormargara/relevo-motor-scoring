"""Servidor de prueba del contrato del modelo de ML (``docs/contrato-modelo-ml.md``).

    python -m relevo.modelo_prueba --puerto 8100
    RELEVO_MODELO_URL=http://localhost:8100 .venv/bin/uvicorn relevo.app:crear_app --factory

**La PD es falsa.** Sale de un hash del CUIT, el período y la versión, alrededor de una
tasa base por segmento: no mira ningún dato del solicitante. Sirve para probar la
integración (fuente, snapshot, rating, sombra, split) sin el repositorio del modelo, nunca
para medir nada. Uno de cada 20 CUIT no tiene datos (404). El rating sale de cortes fijos sobre
esa PD, en la escala que publica cada modelo: el de monotributistas usa 9 ratings, para probar
que Relevo no depende de cuántos tenga. También sirve ``cendeu-pyme`` y ``cendeu-monotributista``
1.0.0 con el nombre, la escala (A–I y X) y el horizonte (6 meses) del modelo real, para levantar
la demo con las reglas v4 sin el repositorio del modelo; uno de cada 50 CUIT sale X. Sin
período, usa el mes anterior al de hoy.

No es parte de la app: nadie lo importa salvo los tests.
"""

from __future__ import annotations

import argparse
import hashlib
import math
from datetime import date
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from relevo.cartera import pd_a_horizonte
from relevo.fuentes.modelo_ml import periodo_de
from relevo.reservados import PORCENTAJE_RESERVADO, REGLA

TASA_BASE = {"pyme": 0.035, "monotributista": 0.06}
# Escalas de rating de prueba: (nombre, pd_hasta). Son del modelo, Relevo no las conoce.
CINCO = (("A", 0.02), ("B", 0.05), ("C", 0.10), ("D", 0.20), ("E", 1.0))
NUEVE = tuple(zip("123456789", (0.005, 0.01, 0.02, 0.035, 0.05, 0.08, 0.12, 0.2, 1.0), strict=True))
# A–I por PD a 6 meses. X no sale de un corte: es un CUIT en situación 3 o peor o fallecido (pd 1.0).
# Este servidor de prueba no lo devuelve nunca; X se prueba contra el servicio real.
CENDEU = (
    *zip("ABCDEFGHI", (0.003, 0.006, 0.01, 0.015, 0.025, 0.04, 0.07, 0.12, 1.0), strict=True),
    ("X", None),
)
MODELOS = [
    {"modelo": "pyme-prueba", "version": "1", "segmento": "pyme", "escala": CINCO},
    {"modelo": "pyme-prueba", "version": "2", "segmento": "pyme", "escala": CINCO},
    {"modelo": "monotributista-prueba", "version": "1", "segmento": "monotributista", "escala": NUEVE},
    {"modelo": "cendeu-pyme", "version": "1.0.0", "segmento": "pyme", "escala": CENDEU, "horizonte_meses": 6},
    {
        "modelo": "cendeu-monotributista",
        "version": "1.0.0",
        "segmento": "monotributista",
        "escala": CENDEU,
        "horizonte_meses": 6,
    },
]


class PedidoPD(BaseModel):
    cuit: str
    segmento: str
    periodo: int | None = None
    modelo: str
    version: str


def _azar(*partes: Any) -> float:
    """Un número en [0, 1) determinístico para esas partes."""
    return int(hashlib.sha256(":".join(map(str, partes)).encode()).hexdigest()[:12], 16) / 16**12


def pd_falsa(cuit: str, segmento: str, periodo: int, version: str) -> float:
    # lognormal de media 1 alrededor de la tasa base; la versión mueve un poco la PD de cada CUIT
    u = min(max(_azar(cuit, periodo, "pd"), 1e-9), 1 - 1e-9)
    z = math.sqrt(2) * _erfinv(2 * u - 1) + 0.3 * (_azar(cuit, version) - 0.5)
    return round(min(0.95, TASA_BASE.get(segmento, 0.05) * math.exp(0.9 * z - 0.405)), 6)


def rating_de(pd: float, escala: tuple[tuple[str, float | None], ...]) -> str:
    return next(nombre for nombre, hasta in escala if hasta is not None and pd <= hasta)


def _erfinv(y: float) -> float:
    a = 0.147
    ln = math.log(1 - y * y)
    t = 2 / (math.pi * a) + ln / 2
    return math.copysign(math.sqrt(math.sqrt(t * t - ln / a) - t), y)


def crear_app(modelos: list[dict[str, Any]] | None = None, exclusion: dict[str, Any] | None = None) -> FastAPI:
    modelos = modelos if modelos is not None else MODELOS
    exclusion = exclusion if exclusion is not None else {"regla": REGLA, "porcentaje": PORCENTAJE_RESERVADO}
    app = FastAPI(title="Modelo de ML de prueba (PD falsa)", version="1")

    @app.get("/v1/modelos")
    def ver_modelos():
        return {
            "modelos": [
                {
                    **{k: v for k, v in m.items() if k != "escala"},
                    "ratings": [nombre for nombre, _ in m.get("escala", CINCO)],
                    "entrenado_en": "2026-11-01",
                    "periodos_entrenamiento": [202401, 202512],
                    **({"exclusion_reservados": exclusion} if exclusion else {}),
                    "metricas": {"auc": 0.5, "nota": "PD falsa: no mide nada"},
                }
                for m in modelos
            ]
        }

    @app.post("/v1/pd")
    def pd(pedido: PedidoPD):
        servido = next((m for m in modelos if (m["modelo"], m["version"]) == (pedido.modelo, pedido.version)), None)
        if servido is None:
            raise HTTPException(400, f"no sirvo {pedido.modelo}@{pedido.version}")
        if _azar(pedido.cuit, "sin-datos") < 0.05:
            raise HTTPException(404, "sin datos del CUIT hasta ese período")
        periodo = pedido.periodo if pedido.periodo is not None else periodo_de(date.today())
        valor = pd_falsa(pedido.cuit, pedido.segmento, periodo, pedido.version)
        horizonte = servido.get("horizonte_meses", 12)
        if horizonte != 12:  # la PD falsa es a 12 meses: se lleva al horizonte del modelo
            valor = round(pd_a_horizonte(valor, 12, horizonte), 6)
        escala = servido.get("escala", CINCO)
        sin_escala = any(hasta is None for _, hasta in escala) and _azar(pedido.cuit, "x") < 0.02
        return {
            "pd": valor,
            "rating": next(n for n, h in escala if h is None) if sin_escala else rating_de(valor, escala),
            "modelo": pedido.modelo,
            "version": pedido.version,
            "periodo_datos": periodo,
        }

    return app


def main(argv: list[str] | None = None) -> None:  # pragma: no cover - levanta un servidor
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--puerto", type=int, default=8100)
    args = parser.parse_args(argv)
    print("Modelo de ML de PRUEBA: la PD es falsa, sirve solo para probar la integración.")
    uvicorn.run(crear_app(), host="127.0.0.1", port=args.puerto)


if __name__ == "__main__":  # pragma: no cover
    main()
