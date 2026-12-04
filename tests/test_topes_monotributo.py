"""Los topes de monotributo: la tabla por vigencia, la variable de ARCA y la oferta de la v6."""

from datetime import date, datetime

import pytest
import yaml

from conftest import BASE_MONOTRIBUTISTA, armar_consultor, solicitud_monotributista
from relevo import topes_monotributo
from relevo.dominio import Veredicto
from relevo.fuentes.arca import Arca
from relevo.motor import evaluar
from relevo.reglas import DIRECTORIO_REGLAS, ReglasInvalidas, cargar_reglas, reglas_desde_dict
from relevo.repositorio import Repositorio
from relevo.servicio import Servicio
from relevo.topes_monotributo import Topes, TopesInvalidos, aviso, cargar, vigentes

TABLAS = (Topes(date(2026, 2, 1), "x", {"A": 1.0}), Topes(date(2026, 8, 1), "x", {"A": 2.0}))


def _archivo(tmp_path, *entradas):
    ruta = tmp_path / "topes.yaml"
    ruta.write_text(yaml.safe_dump(list(entradas)))
    return ruta


def _entrada(desde=date(2026, 8, 1), **cambios):
    return {"desde": desde, "fuente": "x", "topes": {c: i for i, c in enumerate("ABCDEFGHIJK", 1)} | cambios}


def test_la_tabla_del_repo_carga():
    ultima = cargar()[-1]
    assert ultima.desde == date(2026, 8, 1)
    assert (ultima.por_categoria["A"], ultima.por_categoria["K"]) == (12_009_410.45, 126_610_838.75)


@pytest.mark.parametrize(
    ("fecha", "tope"),
    [(date(2026, 1, 31), None), (date(2026, 2, 1), 1.0), (date(2026, 7, 31), 1.0), (date(2026, 8, 1), 2.0)],
)
def test_rige_la_tabla_de_la_fecha(fecha, tope):
    tabla = vigentes(fecha, TABLAS)
    assert (tabla and tabla.por_categoria["A"]) == tope


def test_avisa_cuando_ya_deberia_haber_otra_tabla():
    assert aviso(date(2027, 1, 31), TABLAS) is None
    assert "01/08/2026" in aviso(date(2027, 2, 1), TABLAS)


@pytest.mark.parametrize(
    "entradas",
    [
        [],
        [_entrada(B=1)],  # no crece
        [_entrada(C="mucho")],
        [_entrada(L=99)],
        [_entrada(), _entrada(date(2026, 2, 1))],  # desordenadas
    ],
)
def test_una_tabla_mal_cargada_no_pasa(tmp_path, entradas):
    with pytest.raises(TopesInvalidos):
        cargar(_archivo(tmp_path, *entradas))


def test_un_crudo_guardado_sin_tope_sigue_traduciendose():
    registro = dict.fromkeys(("denominacion", "ganancias", "iva", "integrante_sociedad", "empleador"))
    registro |= {"monotributo": "D", "actividad_monotributo": None}
    variables = Arca().traducir({"registro": registro, "fecha_padron": "2026-11-07"}).variables
    assert variables["categoria_monotributo"] == "D" and variables["tope_facturacion"] is None


def _evaluar(reglas, **arca):
    solicitud = solicitud_monotributista(monto=100_000_000)
    return evaluar(solicitud, reglas, armar_consultor(BASE_MONOTRIBUTISTA, arca=arca))


def test_la_cuota_maxima_sale_del_tope_en_los_dos_brazos():
    reglas = cargar_reglas("monotributista")
    for modelo in reglas.decisores:
        capacidad = reglas.politica_para(modelo).capacidad_pago
        assert capacidad.variable.texto == "arca.tope_facturacion" and capacidad.porcentaje_cuota == 0.30

    (paso,) = [p for p in _evaluar(reglas).pasos("politica") if p.regla == "oferta"]
    assert paso.detalle["cuota_maxima"] == round(30_628_651.43 / 12 * 0.30, 2)
    assert paso.detalle["valores"]["arca.tope_facturacion"] == 30_628_651.43


def test_sin_tope_deriva():
    assert _evaluar(cargar_reglas("monotributista"), tope_facturacion=None).veredicto is Veredicto.DERIVAR


def test_la_v5_sigue_usando_su_tabla():
    (paso,) = [p for p in _evaluar(cargar_reglas("monotributista", version=5)).pasos("politica") if p.regla == "oferta"]
    assert paso.detalle["cuota_maxima"] == 21_000_000 / 12 * 0.30


def test_no_se_puede_usar_el_tope_y_la_tabla_a_la_vez():
    datos = yaml.safe_load((DIRECTORIO_REGLAS / "monotributista.v6.yaml").read_text(encoding="utf-8"))
    datos["politica"]["capacidad_pago"]["ingreso_anual_por_categoria"] = {"A": 1}
    with pytest.raises(ReglasInvalidas, match="no los dos"):
        reglas_desde_dict(datos)


def test_backoffice_avisa_solo_en_monotributista():
    servicio = Servicio(Repositorio(), ahora=lambda: datetime(2030, 1, 1))
    assert "config/topes_monotributo.yaml" in servicio.aviso_topes("monotributista")
    assert servicio.aviso_topes("pyme") is None
    al_dia = Servicio(
        Repositorio(), ahora=lambda: datetime.combine(topes_monotributo.cargar()[-1].desde, datetime.min.time())
    )
    assert al_dia.aviso_topes("monotributista") is None
