"""Edad desde el padrón de personas. Los CUIL y los nombres son inventados."""

import json
import sqlite3
from datetime import date

import pytest

from conftest import BASE_MONOTRIBUTISTA, armar_consultor, solicitud_monotributista
from relevo.consultor import Disponible, SinAntecedentes
from relevo.fuentes import nacimientos
from relevo.fuentes.identidad import IdentidadPorFecha
from relevo.motor import evaluar
from relevo.presentacion import ficha_solicitante

HOY, CORTE = date(2026, 12, 4), date(2026, 10, 30)
CUIL, RELLENO, SIN_INSCRIPCION, EMPRESA = "27301234568", "20301234563", "27222222223", "30712345671"


def linea(cuit, fecha):
    return f"{cuit}{'PEÑA SINTETICA':<160}{'0':<6} {'':11}{fecha:<10}F{'':10}01{'':8}\r\n".encode("latin-1")


@pytest.fixture
def padron(tmp_path):
    arca = tmp_path / "arca.sqlite"
    conexion = sqlite3.connect(arca)
    conexion.execute("CREATE TABLE contribuyentes (cuit INTEGER PRIMARY KEY)")
    conexion.executemany("INSERT INTO contribuyentes VALUES (?)", [(int(c),) for c in (CUIL, RELLENO, EMPRESA)])
    conexion.commit()
    conexion.close()
    lineas = [
        linea(CUIL, "1986-11-11"),
        linea(RELLENO, "1901-01-01"),
        linea(SIN_INSCRIPCION, "1990-01-02"),
        linea(EMPRESA, "2001-05-06"),
        b"linea cortada\r\n",
    ]
    destino = tmp_path / "nacimientos.sqlite"
    assert nacimientos.armar_snapshot(lineas, CORTE, arca, destino) == 1  # ni empresas, ni fuera de ARCA, ni relleno
    return destino


def consultar(cuil, declarada, padron):
    adapter = IdentidadPorFecha(declarada, hoy=lambda: HOY, padron=padron)
    crudo = adapter.consultar(cuil, timeout=1)
    return adapter.traducir(json.loads(json.dumps(crudo)))


@pytest.mark.parametrize("texto", ["", "          ", "1901-01-01", "1902-02-02", "2026-13-01", "2026-11-01"])
def test_fechas_que_cuentan_como_faltantes(texto):
    assert nacimientos.fecha_creible(texto, CORTE) is None


def test_la_edad_sale_del_padron_sin_cargar_nada(padron):
    assert consultar(CUIL, None, padron) == Disponible(
        {"edad": 40, "validada": False, "origen": "padron", "coincide_declarada": None}
    )


@pytest.mark.parametrize(("declarada", "coincide"), [(date(1986, 11, 11), True), (date(1950, 1, 1), False)])
def test_si_hay_dos_fechas_manda_el_padron(padron, declarada, coincide):
    variables = consultar(CUIL, declarada, padron).variables

    assert (variables["edad"], variables["origen"], variables["coincide_declarada"]) == (40, "padron", coincide)


def test_sin_fecha_en_el_padron_usa_la_declarada(padron, tmp_path):
    for cuil, ruta in ((RELLENO, padron), (CUIL, tmp_path / "no_existe.sqlite")):
        variables = consultar(cuil, date(1990, 1, 1), ruta).variables
        assert (variables["edad"], variables["origen"], variables["coincide_declarada"]) == (36, "declarada", None)
        assert consultar(cuil, None, ruta) == SinAntecedentes()


def test_traduce_los_crudos_guardados_antes_del_padron():
    crudo = {"fecha_nacimiento": "1986-11-11", "fecha_consulta": "2026-12-04"}

    assert IdentidadPorFecha(None).traducir(crudo).variables["origen"] == "declarada"


def test_un_archivo_equivocado_no_pisa_el_snapshot(padron, tmp_path):
    with pytest.raises(ValueError, match="archivo correcto"):
        nacimientos.armar_snapshot([b"otra cosa\n"], CORTE, tmp_path / "arca.sqlite", padron)

    assert nacimientos.buscar(padron, CUIL) == {"fecha_nacimiento": "1986-11-11", "fecha_padron": "2026-10-30"}


def test_la_ficha_avisa_si_la_fecha_declarada_no_coincide(reglas_monotributista):
    def nota(coincide):
        identidad = {"edad": 40, "validada": False, "origen": "padron", "coincide_declarada": coincide}
        consultor = armar_consultor(BASE_MONOTRIBUTISTA, identidad=identidad)
        evaluacion = evaluar(solicitud_monotributista(), reglas_monotributista, consultor)
        ficha = ficha_solicitante(CUIL, "monotributista", 2_000_000, 12, evaluacion, [])
        return next(d.nota for d in ficha.datos if d.etiqueta == "Edad")

    assert nota(True) == nota(None) == "identidad: padrón de ARCA (sin verificar)"
    assert nota(False).endswith("no coincide con la fecha declarada")
