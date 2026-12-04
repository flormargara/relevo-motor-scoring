"""Fechas de nacimiento desde el padrón de personas de ARCA que distribuye el BCRA.

El BCRA publica, junto con la Central de Deudores, ``AAAAMMDDPADRON.7Z``: un TXT de ancho fijo en
latin-1 con todas las personas (unos 14 GB). Diseño de registro (``LEAME PADRON.pdf``, posiciones
1-based): CUIT 1-11 · denominación 12-171 · actividad 172-177 · marca de baja 178 · CUIT de
reemplazo 179-189 · **fecha de nacimiento o de contrato social 190-199** · sexo, código postal,
provincia y fecha de fallecimiento.

El snapshot guarda lo mínimo: CUIL y fecha, solo de personas humanas que figuran en el snapshot de
ARCA (``arca.sqlite``); sin inscripción vigente la solicitud se rechaza igual. Son datos personales:
queda en ``data/`` (fuera de git) y ``scripts/datos_s3.sh`` no lo sincroniza.

Armar el snapshot (después del de ARCA, con la fecha del padrón):

    bsdtar -xOf 20261030PADRON.7Z Padron_ARCA.txt | \\
        python -m relevo.fuentes.nacimientos 2026-10-30 data/arca.sqlite data/nacimientos.sqlite
"""

from __future__ import annotations

import sqlite3
import sys
from collections.abc import Iterable, Iterator
from datetime import date
from pathlib import Path
from typing import Any

from relevo.identificacion import tipo_persona

SNAPSHOT_POR_DEFECTO = Path(__file__).resolve().parents[3] / "data" / "nacimientos.sqlite"

# El padrón usa 1901-01-01 como "fecha no informada" y tiene otro valor de relleno sin documentar,
# 1902-02-02. Nadie nacido antes de 1910 pide un crédito: todas esas fechas cuentan como faltantes.
PRIMERA_FECHA = date(1910, 1, 1)


def fecha_creible(texto: str, corte: date) -> date | None:
    """La fecha, o ``None`` si está vacía, es inválida, es un valor de relleno o es posterior al padrón."""
    try:
        fecha = date.fromisoformat(texto)
    except ValueError:
        return None
    return fecha if PRIMERA_FECHA <= fecha <= corte else None


def buscar(ruta: Path, cuil: str) -> dict[str, Any] | None:
    """``{fecha_nacimiento, fecha_padron}`` del CUIL, o ``None`` si no está o no hay snapshot."""
    if not ruta.is_file() or not cuil.isdigit():
        return None
    conexion = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True)
    try:
        fila = conexion.execute("SELECT fecha FROM nacimientos WHERE cuil = ?", (int(cuil),)).fetchone()
        (corte,) = conexion.execute("SELECT valor FROM meta WHERE clave = 'fecha_padron'").fetchone()
    finally:
        conexion.close()
    return {"fecha_nacimiento": fila[0], "fecha_padron": corte} if fila else None


# --- armado del snapshot ----------------------------------------------------


def armar_snapshot(lineas: Iterable[bytes], corte: date, arca: Path, destino: Path) -> int:
    """Escribe el snapshot con las personas de ``arca`` que tienen una fecha creíble. Devuelve cuántas son."""
    conexion = sqlite3.connect(f"file:{arca}?mode=ro", uri=True)
    try:
        inscriptos = {c for (c,) in conexion.execute("SELECT cuit FROM contribuyentes")}
    finally:
        conexion.close()

    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_suffix(".tmp")
    temporal.unlink(missing_ok=True)
    conexion = sqlite3.connect(temporal)
    try:
        conexion.execute("CREATE TABLE nacimientos (cuil INTEGER PRIMARY KEY, fecha TEXT NOT NULL)")
        conexion.execute("CREATE TABLE meta (clave TEXT PRIMARY KEY, valor TEXT)")
        conexion.executemany("INSERT OR REPLACE INTO nacimientos VALUES (?, ?)", _registros(lineas, corte, inscriptos))
        conexion.execute("INSERT INTO meta VALUES ('fecha_padron', ?)", (corte.isoformat(),))
        conexion.commit()
        (cantidad,) = conexion.execute("SELECT COUNT(*) FROM nacimientos").fetchone()
    finally:
        conexion.close()
    if not cantidad:
        temporal.unlink()
        raise ValueError("ninguna línea del padrón tiene una persona de ARCA con fecha: ¿es el archivo correcto?")
    temporal.replace(destino)
    return cantidad


def _registros(lineas: Iterable[bytes], corte: date, inscriptos: set[int]) -> Iterator[tuple[int, str]]:
    for linea in lineas:
        cuil = linea[:11]
        if not cuil.isdigit() or int(cuil) not in inscriptos or tipo_persona(cuil.decode()) != "humana":
            continue
        if fecha := fecha_creible(linea[189:199].decode("latin-1"), corte):
            yield int(cuil), fecha.isoformat()


if __name__ == "__main__":  # pragma: no cover
    if len(sys.argv) != 4:
        sys.exit("uso: … | python -m relevo.fuentes.nacimientos <fecha del padrón> <arca.sqlite> <destino.sqlite>")
    total = armar_snapshot(sys.stdin.buffer, date.fromisoformat(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
    print(f"snapshot de nacimientos con {total} personas en {sys.argv[3]}")
