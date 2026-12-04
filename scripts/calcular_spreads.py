"""Calcula los spreads por rating a partir de config/politica_spreads.yaml.

Uso:
    python scripts/calcular_spreads.py              # muestra la tabla
    python scripts/calcular_spreads.py --escribir   # reescribe spread_por_rating en las reglas

Fórmula: spread = pérdida esperada a 12 meses + costo operativo + costo de capital + margen,
con pérdida esperada = tasa de malos a 12 meses × LGD. La tasa a 12 meses sale de la observada a 6 meses
por rating (`malos_6m`), con hazard constante.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parent.parent
CONFIG = RAIZ / "config" / "politica_spreads.yaml"
DECIMALES = 1


def a_12_meses(malos_6m: float) -> float:
    return 1 - (1 - malos_6m) ** 2


def spreads(config: dict) -> dict[str, dict[str, float]]:
    p = config["parametros"]
    resultado: dict[str, dict[str, float]] = {}
    for segmento, datos in config["segmentos"].items():
        tabla = {}
        for rating in datos["aprobados"]:
            malos_12 = a_12_meses(datos["malos_6m"][rating])
            perdida = malos_12 * p["lgd"] * 100
            total = perdida + p["costo_operativo_pp"] + p["costo_capital_pp"] + p["margen_pp"]
            tabla[rating] = round(total, DECIMALES)
        for rating, referencia in datos.get("derivados", {}).items():
            tabla[rating] = tabla[referencia]
        resultado[segmento] = tabla
    return resultado


def linea_spread(tabla: dict[str, float]) -> str:
    return "  spread_por_rating: {" + ", ".join(f"{r}: {v:g}" for r, v in tabla.items()) + "}"


def escribir(config: dict, tablas: dict[str, dict[str, float]]) -> None:
    for segmento, datos in config["segmentos"].items():
        ruta = RAIZ / datos["regla"]
        texto = ruta.read_text(encoding="utf-8")
        nueva, n = re.subn(
            r"^  spread_por_rating:.*$",
            linea_spread(tablas[segmento]).replace("\\", r"\\"),
            texto,
            flags=re.MULTILINE,
        )
        if n != 1:
            sys.exit(f"{ruta}: se esperaba una línea spread_por_rating, hay {n}")
        ruta.write_text(nueva, encoding="utf-8")
        print(f"actualizado {ruta.relative_to(RAIZ)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--escribir", action="store_true", help="reescribe spread_por_rating en las reglas")
    args = parser.parse_args()

    config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    tablas = spreads(config)
    for segmento, tabla in tablas.items():
        print(f"{segmento}: " + ", ".join(f"{r} {v:g}" for r, v in tabla.items()))
    if args.escribir:
        escribir(config, tablas)


if __name__ == "__main__":
    main()
