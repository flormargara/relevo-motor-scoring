"""Los topes de facturación del monotributo, por período de vigencia (``config/topes_monotributo.yaml``).

Son un dato de ARCA que cambia cada seis meses, no una decisión de política: por eso no viven en las reglas.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path

import yaml

ARCHIVO = Path(__file__).resolve().parents[2] / "config" / "topes_monotributo.yaml"
CATEGORIAS = "ABCDEFGHIJK"
MESES_DE_VIGENCIA = 6


class TopesInvalidos(ValueError):
    pass


@dataclass(frozen=True)
class Topes:
    desde: date
    fuente: str
    por_categoria: dict[str, float]

    @property
    def vence(self) -> date:
        """Desde cuándo debería haber una tabla nueva."""
        meses = self.desde.month - 1 + MESES_DE_VIGENCIA
        return date(self.desde.year + meses // 12, meses % 12 + 1, 1)


@cache
def cargar(archivo: Path = ARCHIVO) -> tuple[Topes, ...]:
    """Las tablas, de la más vieja a la más nueva. Un error de carga no llega a una oferta: no arranca."""
    tablas = []
    for entrada in yaml.safe_load(archivo.read_text(encoding="utf-8")):
        desde, topes = entrada["desde"], entrada["topes"]
        if not isinstance(desde, date) or "".join(topes) != CATEGORIAS:
            raise TopesInvalidos(f"{archivo.name}: {desde}: se espera una fecha y las categorías A a K, en orden")
        valores = list(topes.values())
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0 for v in valores):
            raise TopesInvalidos(f"{archivo.name}: {desde}: los topes tienen que ser números positivos")
        if any(a >= b for a, b in zip(valores, valores[1:], strict=False)):
            raise TopesInvalidos(f"{archivo.name}: {desde}: los topes tienen que crecer de A a K")
        tablas.append(Topes(desde, entrada["fuente"], {k: float(v) for k, v in topes.items()}))
    fechas = [t.desde for t in tablas]
    if not fechas or fechas != sorted(set(fechas)):
        raise TopesInvalidos(f"{archivo.name}: se espera al menos una tabla, ordenadas por fecha y sin repetir")
    return tuple(tablas)


def vigentes(fecha: date, tablas: tuple[Topes, ...] | None = None) -> Topes | None:
    """La tabla que regía en esa fecha, o ``None`` si es anterior a la primera cargada."""
    anteriores = [t for t in (tablas or cargar()) if t.desde <= fecha]
    return anteriores[-1] if anteriores else None


def aviso(hoy: date, tablas: tuple[Topes, ...] | None = None) -> str | None:
    """Qué decir si la última tabla ya debería haberse reemplazado."""
    ultima = (tablas or cargar())[-1]
    if hoy < ultima.vence:
        return None
    return (
        f"los topes cargados rigen desde el {ultima.desde:%d/%m/%Y} y ARCA los actualiza cada {MESES_DE_VIGENCIA} "
        "meses: agregar los nuevos en config/topes_monotributo.yaml"
    )
