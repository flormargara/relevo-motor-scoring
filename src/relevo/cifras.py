"""Control de cifras del chat: cada número del texto tiene que salir de algo que calculó el código.

El agente del chat explica resultados ya calculados y no hace cuentas (ADR 0001). Una cifra que no
está en el resultado, aunque sea una resta bien hecha, no la respalda nada. ``sin_respaldo`` las
encuentra para pedir que el texto se reescriba o, si sigue, mostrarlo con un aviso.

Acepta las formas en que se escribe un número en castellano: ``56,8 %`` de 0,568, ``11.206 millones``
de 11.206.455.000, ``1.500``. No acepta números que no aparecen en ningún lado.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

# Los que el prompt explica y puede repetir: horizontes, IC 95 %, 30+ días en 3 meses, 90 días.
PERMITIDOS = frozenset({0, 1, 2, 3, 6, 12, 30, 90, 95, 100})
_PALABRAS = {"dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10}

_QUITAR = re.compile(
    r"\b\d{4}-\d{2}(-\d{2})?\b"  # fechas y cohortes
    r"|\b\d{1,2}/\d{1,2}(/\d{2,4})?\b"
    r"|\b\d{1,2}\.\d{1,2}\.\d{1,2}\b"  # versiones (1.0.0)
    r"|[A-Za-z_@]\d+(?:\.\d+)*"  # v5, pd_12m
)
_NUMERO = re.compile(r"(?<![\w.,])\d[\d.,]*\d(?!\w)|(?<![\w.,])\d(?!\w)")
_MILLONES = re.compile(r"^\s*(millones|millón|mill\.?|M\b)", re.IGNORECASE)
_MILES = re.compile(r"^\s*mil\b", re.IGNORECASE)


def numeros(texto: str) -> list[tuple[str, float, int]]:
    """(como aparece, valor, decimales) de cada número del texto, con ``millones`` y ``mil`` aplicados."""
    limpio = _QUITAR.sub(" ", texto)
    salida = []
    for m in _NUMERO.finditer(limpio):
        crudo = m.group().rstrip(".,")
        valor, decimales = _valor(crudo)
        if valor is None:
            continue
        resto = limpio[m.end() :]
        if _MILLONES.match(resto):
            valor, decimales = valor * 1e6, decimales - 6
        elif _MILES.match(resto):
            valor, decimales = valor * 1e3, decimales - 3
        salida.append((crudo, valor, decimales))
    return salida


def _valor(crudo: str) -> tuple[float | None, int]:
    if "," in crudo:
        entero, _, decimal = crudo.rpartition(",")
        entero = entero.replace(".", "")
        if not (entero.isdigit() and decimal.isdigit()):
            return None, 0
        return float(f"{entero}.{decimal}"), len(decimal)
    if "." in crudo:
        if re.fullmatch(r"[1-9]\d{0,2}(\.\d{3})+", crudo):
            return float(crudo.replace(".", "")), 0
        if re.fullmatch(r"\d+\.\d+", crudo):
            return float(crudo), len(crudo.split(".")[1])
        return None, 0
    return float(crudo), 0


def valores(*fuentes: Any) -> set[float]:
    """Los números de estructuras JSON o textos, con los largos de las listas."""
    salida: set[float] = set()

    def recorrer(x: Any) -> None:
        if isinstance(x, bool) or x is None:
            return
        if isinstance(x, int | float):
            salida.add(abs(float(x)))  # "baja 7,3 puntos" cita la diferencia -7,3
        elif isinstance(x, str):
            salida.update(v for _, v, _ in numeros(x))
            salida.update(float(n) for w, n in _PALABRAS.items() if re.search(rf"\b{w}\b", x, re.IGNORECASE))
        elif isinstance(x, dict):
            for k, v in x.items():
                recorrer(k)
                recorrer(v)
        elif isinstance(x, list | tuple | set):
            salida.add(float(len(x)))
            for v in x:
                recorrer(v)

    for fuente in fuentes:
        recorrer(fuente)
    return salida


def _coincide(valor: float, decimales: int, candidato: float) -> bool:
    tolerancia = 0.5 * 10.0 ** (-decimales) + 1e-9
    return any(abs(c - valor) <= tolerancia for c in (candidato, candidato * 100, candidato / 100))


def sin_respaldo(texto: str, respaldo: Iterable[float]) -> list[str]:
    """Los números del texto que no son ninguno del respaldo, en ninguna de sus formas (tal cual, en
    porcentaje o en millones)."""
    candidatos = sorted(set(respaldo))
    sueltos = []
    for crudo, valor, decimales in numeros(texto):
        if decimales <= 0 and valor in PERMITIDOS:
            continue
        if not any(_coincide(valor, decimales, c) for c in candidatos):
            # "de 11.206 a 9.214 millones": el sufijo quedó en el segundo número
            if not (decimales >= 0 and any(_coincide(valor * 1e6, decimales - 6, c) for c in candidatos)):
                sueltos.append(crudo)
    return sueltos
