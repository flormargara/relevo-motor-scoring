"""El split del control: cada modelo que decide aplica su propia política (ADR 0010)."""

import copy

import pytest
import yaml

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
    assert politica_modelo.rechazar_ratings == ("F", "G", "H", "I", "X")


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
