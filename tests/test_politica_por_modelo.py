"""El split del control: cada modelo que decide aplica su propia política (ADR 0010)."""

import copy

import pytest
import yaml

from conftest import (
    BASE_MONOTRIBUTISTA,
    BASE_PYME,
    armar_consultor,
    solicitud_monotributista,
    solicitud_pyme,
)
from relevo.dominio import Veredicto
from relevo.motor import evaluar
from relevo.reglas import DIRECTORIO_REGLAS, ReglasInvalidas, cargar_reglas, reglas_desde_dict


@pytest.mark.parametrize("segmento", ["pyme", "monotributista"])
def test_el_scorecard_del_control_usa_la_politica_de_la_v3(segmento):
    reglas = cargar_reglas(segmento)
    cendeu, scorecard = reglas.split[0].scorecard, reglas.split[1].scorecard

    politica_modelo = reglas.politica_para(cendeu)
    politica_control = reglas.politica_para(scorecard)

    assert politica_modelo is reglas.politica
    assert politica_control.rechazar_ratings == ("E",)  # la v3 rechaza E
    assert "E" not in politica_control.spread_por_rating
    assert "F" not in politica_control.spread_por_rating  # F no existe en la escala del scorecard
    assert politica_modelo.rechazar_ratings == ("F", "G", "H", "I")
    assert politica_modelo.derivar_ratings == ("X",)


@pytest.mark.parametrize("segmento", ["pyme", "monotributista"])
def test_los_pesos_del_control_son_90_10(segmento):
    reglas = cargar_reglas(segmento)
    assert [(b.scorecard.modelo, b.peso) for b in reglas.split] == [
        (f"cendeu-{segmento}.1.0.0.json", 90),
        (f"{segmento}.v2.json", 10),
    ]


def test_politica_por_modelo_de_un_modelo_que_no_decide_no_carga():
    datos = yaml.safe_load((DIRECTORIO_REGLAS / "pyme.v4.yaml").read_text(encoding="utf-8"))
    datos = copy.deepcopy(datos)
    datos["politica_por_modelo"] = {"monotributista.v2.json": datos["politica_por_modelo"]["pyme.v2.json"]}
    with pytest.raises(ReglasInvalidas, match="no es un modelo que decide"):
        reglas_desde_dict(datos)


def _evaluar_x(segmento, **cendeu):
    """Un solicitante que el modelo de la Central marca X (alguna deuda en situación 3 o peor)."""
    base, solicitud = {
        "pyme": (BASE_PYME, solicitud_pyme()),
        "monotributista": (BASE_MONOTRIBUTISTA, solicitud_monotributista()),
    }[segmento]
    id = f"cendeu-{segmento}@1.0.0"
    modelos = {id: {**base["modelo_ml"]["modelos"][id], "pd": 1.0, "rating": "X"}}
    consultor = armar_consultor(base, modelo_ml={"modelos": modelos}, cendeu={"peor_situacion_12m": 5, **cendeu})
    return evaluar(solicitud, cargar_reglas(segmento), consultor)


@pytest.mark.parametrize("segmento", ["pyme", "monotributista"])
def test_x_con_deuda_chica_va_a_un_analista(segmento):
    evaluacion = _evaluar_x(segmento, deuda_irregular_12m=86_000, proporcion_irregular_12m=0.0001)

    assert evaluacion.rating == "X" and evaluacion.veredicto is Veredicto.DERIVAR
    assert "politica: rating X" in evaluacion.motivos
    spreads = cargar_reglas(segmento).politica.spread_por_rating
    assert spreads["X"] == spreads["E"]  # referencia para el analista
    assert evaluacion.oferta.tasa_nominal_anual == 30.0 + spreads["E"]


@pytest.mark.parametrize("segmento", ["pyme", "monotributista"])
def test_x_con_deuda_material_lo_rechaza_el_killer(segmento):
    evaluacion = _evaluar_x(segmento, deuda_irregular_12m=600_000, proporcion_irregular_12m=0.03)

    assert evaluacion.veredicto is Veredicto.RECHAZADO
    assert any(m.startswith("situacion_bcra_3_o_peor") for m in evaluacion.motivos)
