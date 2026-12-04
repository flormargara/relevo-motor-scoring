"""Identidad: edad del solicitante a partir de su fecha de nacimiento.

La fuente ``identidad`` expone siempre las mismas variables, venga el dato de donde venga:

- ``edad``: años cumplidos a la fecha de consulta.
- ``validada``: si un organismo confirmó la identidad del solicitante.
- ``origen``: ``padron`` (padrón de ARCA, ver ``nacimientos``), ``declarada`` (la cargó el analista
  en el alta) o ``renaper``.
- ``coincide_declarada``: si la fecha declarada es la del padrón; sin dato cuando falta una de las dos.

Manda el padrón; la declarada se usa solo si el padrón no tiene una fecha creíble. Ninguna de las
dos cuenta como validada. En producción, el adapter de RENAPER (servicio de validación de identidad,
con Convenio Único de Confronte de Datos) devuelve las mismas variables con ``origen="renaper"`` y
``validada=True``, así que las reglas y la ficha no cambian.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from relevo.consultor import Disponible, ResultadoFuente, SinAntecedentes
from relevo.fuentes import Variable, nacimientos

ORIGEN_DECLARADA = "declarada"
ORIGEN_PADRON = "padron"


def calcular_edad(nacimiento: date, hoy: date) -> int:
    return hoy.year - nacimiento.year - ((hoy.month, hoy.day) < (nacimiento.month, nacimiento.day))


VARIABLES_IDENTIDAD = {
    "edad": Variable("entero", "Edad en años"),
    "validada": Variable("booleano", "La identidad está validada por un organismo (RENAPER)"),
    "origen": Variable("texto", "De dónde sale la fecha: padron, declarada, simulada o renaper"),
    "coincide_declarada": Variable("booleano", "La fecha declarada es la misma que la del padrón"),
}


class IdentidadPorFecha:
    """Edad desde el padrón (``padron`` es la ruta del snapshot) o desde la fecha declarada."""

    nombre = "identidad"
    variables = VARIABLES_IDENTIDAD

    def __init__(self, declarada: date | None, hoy: Callable[[], date] = date.today, padron: Path | None = None):
        self.declarada = declarada
        self.hoy = hoy
        self.padron = padron

    def consultar(self, identificacion: str, timeout: float) -> dict[str, Any] | None:
        registro = nacimientos.buscar(self.padron, identificacion) if self.padron else None
        if registro is None and self.declarada is None:
            return None
        return {
            "fecha_nacimiento": self.declarada.isoformat() if self.declarada else None,
            "padron": registro,
            "fecha_consulta": self.hoy().isoformat(),
        }

    def traducir(self, crudo: dict[str, Any] | None) -> ResultadoFuente:
        if crudo is None:
            return SinAntecedentes()
        hoy = date.fromisoformat(crudo["fecha_consulta"])
        declarada = crudo["fecha_nacimiento"]
        padron = (crudo.get("padron") or {}).get("fecha_nacimiento")  # los crudos viejos no tienen padrón
        return Disponible(
            {
                "edad": calcular_edad(date.fromisoformat(padron or declarada), hoy),
                "validada": False,
                "origen": ORIGEN_PADRON if padron else ORIGEN_DECLARADA,
                "coincide_declarada": padron == declarada if padron and declarada else None,
            }
        )
